use route_engine::network::{Costs, Network, Objective, Point, Vehicle, rest_plan};
use route_engine::planner::{OptimiseError, OptimiseRequest, PlanRequest, optimise, plan};
use serde_json::json;

const WARSAW: Point = Point {
    lat: 52.2297,
    lon: 21.0122,
};
const BERLIN: Point = Point {
    lat: 52.5200,
    lon: 13.4050,
};
const PRAGUE: Point = Point {
    lat: 50.0755,
    lon: 14.4378,
};
const GDANSK: Point = Point {
    lat: 54.3520,
    lon: 18.6466,
};
const LONDON: Point = Point {
    lat: 51.5074,
    lon: -0.1278,
};

fn request(points: Vec<Point>) -> PlanRequest {
    PlanRequest {
        points,
        vehicle: Vehicle::default(),
        costs: Costs::default(),
    }
}

fn km(network: &Network, from: Point, to: Point, vehicle: &Vehicle) -> f64 {
    network
        .explore(from, vehicle, Objective::Shortest, &Costs::default())
        .to(to)
        .unwrap()
        .totals
        .km
}

#[test]
fn warsaw_to_berlin_is_575_km_via_swiecko() {
    let options = plan(&Network::load(), &request(vec![WARSAW, BERLIN])).unwrap();
    let fastest = &options[0];
    assert_eq!(fastest.km, 575.0);
    assert_eq!(fastest.borders.len(), 1);
    assert_eq!(fastest.borders[0].name_en, "Świecko (border)");
    assert_eq!(fastest.km_by_country["DE"], 98.0);
}

#[test]
fn each_objective_is_no_worse_than_the_others_on_its_own_measure() {
    let network = Network::load();
    for (from, to) in [
        (WARSAW, BERLIN),
        (GDANSK, PRAGUE),
        (WARSAW, LONDON),
        (PRAGUE, GDANSK),
    ] {
        let o = plan(&network, &request(vec![from, to])).unwrap();
        let (fastest, shortest, cheapest) = (&o[0], &o[1], &o[2]);
        for other in &o {
            assert!(shortest.km <= other.km);
            assert!(cheapest.operating_cost_eur <= other.operating_cost_eur + 0.01);
            assert!(
                fastest.driving_minutes + fastest.ferry_minutes
                    <= other.driving_minutes + other.ferry_minutes
            );
        }
    }
}

#[test]
fn restricted_roads_are_avoided_by_vehicles_that_do_not_fit() {
    let network = Network::load();
    let wroclaw = Point {
        lat: 51.1079,
        lon: 17.0385,
    };
    let low = Vehicle {
        height_m: 3.0,
        ..Vehicle::default()
    };
    let high = Vehicle {
        height_m: 4.2,
        ..Vehicle::default()
    };
    // The direct road over Kudowa is limited to 4.0 m in the planning network.
    assert!(km(&network, wroclaw, PRAGUE, &low) < km(&network, wroclaw, PRAGUE, &high));
}

#[test]
fn a_vehicle_part_way_along_a_motorway_is_not_sent_backwards() {
    let network = Network::load();
    // Near Konin, between Stryków and Poznań.
    let konin = Point {
        lat: 52.20,
        lon: 18.25,
    };
    let remaining = km(&network, konin, BERLIN, &Vehicle::default());
    assert!((340.0..430.0).contains(&remaining), "{remaining}");
}

#[test]
fn ferries_add_time_and_cost_but_no_road_kilometres() {
    let o = plan(&Network::load(), &request(vec![WARSAW, LONDON])).unwrap();
    assert!(o[0].ferry_minutes > 0.0);
    assert!(o[0].toll_eur > 160.0);
    assert!((1500.0..1800.0).contains(&o[0].km), "{}", o[0].km);
}

#[test]
fn rest_follows_the_driving_time_rules() {
    assert_eq!(
        (rest_plan(270.0).breaks, rest_plan(270.0).daily_rests),
        (0, 0)
    );
    assert_eq!(
        (rest_plan(271.0).breaks, rest_plan(271.0).daily_rests),
        (1, 0)
    );
    assert_eq!(
        (rest_plan(541.0).breaks, rest_plan(541.0).daily_rests),
        (1, 1)
    );
    assert_eq!(rest_plan(541.0).rest_minutes, 45.0 + 660.0);
}

#[test]
fn low_emission_zones_are_reported_only_at_stops() {
    let mut r = request(vec![WARSAW, BERLIN]);
    r.vehicle.euro_class = 4;
    let zones = &plan(&Network::load(), &r).unwrap()[0].low_emission_zones;
    assert_eq!(zones.len(), 2);
    assert!(!zones[0].admitted && zones[1].admitted);
}

fn round_trip(stops: serde_json::Value, capacity: f64) -> OptimiseRequest {
    serde_json::from_value(json!({
        "start": WARSAW, "end": WARSAW, "stops": stops, "capacity_kg": capacity, "objective": "shortest"
    }))
    .unwrap()
}

#[test]
fn multi_drop_order_is_improved_and_respects_precedence() {
    let request = round_trip(
        json!([
            {"id": "gdansk", "lat": 54.352, "lon": 18.6466, "load_kg": -3000.0},
            {"id": "krakow", "lat": 50.0647, "lon": 19.945, "load_kg": 5000.0},
            {"id": "torun", "lat": 53.0138, "lon": 18.5984, "load_kg": -5000.0, "after": "krakow"},
            {"id": "katowice", "lat": 50.2649, "lon": 19.0238, "load_kg": -2000.0},
        ]),
        20000.0,
    );
    let result = optimise(&Network::load(), &request).unwrap();
    let position = |id: &str| result.visits.iter().position(|v| v.id == id).unwrap();
    assert!(position("krakow") < position("torun"));
    assert!(result.km < result.requested_order_km.unwrap());
    assert!(result.proven_optimal);
    assert_eq!(result.visits.last().unwrap().load_after_kg, 0.0);
}

#[test]
fn an_overloaded_plan_is_refused() {
    let request = round_trip(
        json!([{"id": "a", "lat": 50.0, "lon": 19.9, "load_kg": 30000.0}]),
        24000.0,
    );
    assert_eq!(
        optimise(&Network::load(), &request).err(),
        Some(OptimiseError::Infeasible)
    );
}

#[test]
fn delivery_windows_decide_the_order() {
    let request = round_trip(
        json!([
            {"id": "near", "lat": 51.7592, "lon": 19.456, "load_kg": -100.0},
            {"id": "urgent", "lat": 51.2465, "lon": 22.5684, "load_kg": -100.0, "close_minute": 200.0},
        ]),
        1000.0,
    );
    let result = optimise(&Network::load(), &request).unwrap();
    assert_eq!(result.visits[0].id, "urgent");
    assert_eq!(result.late_stops, 0);
}

#[test]
fn the_heuristic_stays_close_to_the_exact_answer() {
    let cities = [
        (54.352, 18.6466),
        (53.4285, 14.5528),
        (52.4064, 16.9252),
        (51.1079, 17.0385),
        (50.2649, 19.0238),
        (50.0647, 19.945),
        (50.0412, 21.9991),
        (51.2465, 22.5684),
        (53.1325, 23.1688),
    ];
    let stops = |n: usize| {
        cities[..n].iter().enumerate()
            .map(|(i, (lat, lon))| json!({"id": i.to_string(), "lat": lat, "lon": lon, "load_kg": -100.0}))
            .collect::<Vec<_>>()
    };
    let network = Network::load();
    let exact = optimise(&network, &round_trip(json!(stops(8)), 2000.0)).unwrap();
    let heuristic = optimise(&network, &round_trip(json!(stops(9)), 2000.0)).unwrap();
    assert!(!heuristic.proven_optimal);
    // The ninth city adds a leg, so the tour may grow, but not wildly.
    assert!(
        heuristic.km < exact.km * 1.25,
        "{} vs {}",
        heuristic.km,
        exact.km
    );
}
