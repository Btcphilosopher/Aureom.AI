use matching_engine::{Candidate, Cargo, Exclusion, MatchRequest, Settings, evaluate, run};
use route_engine::network::Network;
use serde_json::json;

fn cargo(extra: serde_json::Value) -> Cargo {
    let mut base = json!({
        "id": "cargo", "origin": {"lat": 52.2297, "lon": 21.0122}, "destination": {"lat": 52.52, "lon": 13.405},
        "destination_country": "DE", "collect_at": 1000.0, "deliver_by": 4000.0, "weight_kg": 12000.0,
        "volume_m3": 50.0, "pallets": 20, "price_eur": 1150.0
    });
    base.as_object_mut()
        .unwrap()
        .extend(extra.as_object().unwrap().clone());
    serde_json::from_value(base).unwrap()
}

fn truck(extra: serde_json::Value) -> Candidate {
    // The curtainsider in Łódź from the product brief.
    let mut base = json!({
        "id": "truck", "vehicle_type": "curtainsider", "at": {"lat": 51.7592, "lon": 19.456},
        "available_from": 0.0, "available_until": 100000.0, "weight_kg": 18000.0, "volume_m3": 90.0,
        "pallet_places": 33, "consumption_l_100km": 28.0, "running_cost_eur_km": 0.28, "reliability": 90.0
    });
    base.as_object_mut()
        .unwrap()
        .extend(extra.as_object().unwrap().clone());
    serde_json::from_value(base).unwrap()
}

fn excluded(c: serde_json::Value, v: serde_json::Value) -> Exclusion {
    evaluate(&Network::load(), &cargo(c), &truck(v), &Settings::default()).unwrap_err()
}

#[test]
fn warsaw_berlin_from_lodz() {
    let m = evaluate(
        &Network::load(),
        &cargo(json!({})),
        &truck(json!({})),
        &Settings::default(),
    )
    .unwrap();
    assert_eq!(m.loaded_km, 575.0);
    assert_eq!(m.empty_km, 137.0);
    assert!((m.fuel_cost_eur - 712.0 * 0.28 * 1.40).abs() < 0.01);
    let sum = m.fuel_cost_eur + m.toll_cost_eur + m.driver_cost_eur + m.vehicle_cost_eur;
    assert!((m.operating_cost_eur - sum).abs() < 0.03);
    assert!((m.estimated_margin_eur - (1150.0 - m.operating_cost_eur)).abs() < 0.01);
    assert!((0.0..=100.0).contains(&m.score));
    assert!((m.score - m.components.iter().map(|c| c.points).sum::<f64>()).abs() < 0.05);
    assert!((m.components.iter().map(|c| c.max).sum::<f64>() - 100.0).abs() < 0.05);
}

#[test]
fn hard_requirements_exclude() {
    assert_eq!(
        excluded(json!({"weight_kg": 19000.0}), json!({})),
        Exclusion::Capacity
    );
    assert_eq!(
        excluded(json!({"pallets": 34}), json!({})),
        Exclusion::Capacity
    );
    assert_eq!(
        excluded(json!({"vehicle_types": ["tanker"]}), json!({})),
        Exclusion::VehicleType
    );
    assert_eq!(
        excluded(json!({"equipment": ["tail_lift"]}), json!({})),
        Exclusion::Equipment
    );
    assert_eq!(
        excluded(json!({"adr": true}), json!({})),
        Exclusion::Equipment
    );
    assert_eq!(
        excluded(json!({"temp_max_c": -18.0}), json!({})),
        Exclusion::Temperature
    );
    let warm_only = json!({"temp_min_c": 2.0, "temp_max_c": 12.0});
    assert_eq!(
        excluded(json!({"temp_max_c": -18.0}), warm_only),
        Exclusion::Temperature
    );
    assert_eq!(
        excluded(json!({}), json!({"available_from": 2000.0})),
        Exclusion::Availability
    );
    assert_eq!(
        excluded(json!({}), json!({"available_from": 990.0})),
        Exclusion::TooLate
    );
    assert_eq!(
        excluded(json!({"deliver_by": 1300.0}), json!({})),
        Exclusion::TooLate
    );
    assert_eq!(
        excluded(json!({}), json!({"at": {"lat": 45.46, "lon": 9.19}})),
        Exclusion::TooFar
    );
}

#[test]
fn fewer_empty_kilometres_rank_first() {
    let request = MatchRequest {
        cargo: vec![cargo(json!({}))],
        vehicles: vec![
            truck(json!({"id": "gdansk", "at": {"lat": 54.352, "lon": 18.6466}})),
            truck(json!({"id": "lodz"})),
            truck(json!({"id": "warsaw", "at": {"lat": 52.23, "lon": 21.01}})),
            truck(json!({"id": "small", "weight_kg": 1000.0})),
        ],
        settings: Settings::default(),
        limit: 10,
    };
    let result = &run(&Network::load(), &request)[0];
    let order: Vec<&str> = result
        .matches
        .iter()
        .map(|m| m.vehicle_id.as_str())
        .collect();
    assert_eq!(order, ["warsaw", "lodz", "gdansk"]);
    assert_eq!((result.considered, result.excluded.capacity), (4, 1));
}

#[test]
fn a_new_carrier_is_neither_favoured_nor_buried() {
    let network = Network::load();
    let score = |r: serde_json::Value| {
        evaluate(
            &network,
            &cargo(json!({})),
            &truck(json!({"reliability": r})),
            &Settings::default(),
        )
        .unwrap()
        .score
    };
    assert!(score(json!(20.0)) < score(json!(null)) && score(json!(null)) < score(json!(95.0)));
}

#[test]
fn a_night_before_loading_counts_as_daily_rest() {
    // Łódź–Warszawa–Berlin is more than nine hours at the wheel. Within one duty it needs a daily rest
    // on the way; a driver who reaches Warszawa the day before starts rested and arrives the same day.
    let same_day = json!({"collect_at": 1000.0, "deliver_by": 1900.0});
    assert_eq!(
        excluded(same_day.clone(), json!({"available_from": 800.0})),
        Exclusion::TooLate
    );
    let early = evaluate(
        &Network::load(),
        &cargo(same_day),
        &truck(json!({"available_from": 0.0})),
        &Settings::default(),
    );
    assert!(early.is_ok());
}
