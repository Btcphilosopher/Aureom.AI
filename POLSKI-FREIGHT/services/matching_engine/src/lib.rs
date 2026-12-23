//! Scores available vehicles against freight orders.
//!
//! Hard requirements exclude a vehicle outright. Everything else contributes to a 0-100
//! score whose components are returned, so each proposal can be explained.

use rayon::prelude::*;
use route_engine::network::{
    Costs, DAILY_REST_MINUTES, Network, Objective, Point, Totals, Vehicle as RoadVehicle, rest_plan,
};
use route_engine::planner::{cents, round};
use serde::{Deserialize, Serialize};

#[derive(Clone, Deserialize)]
pub struct Cargo {
    pub id: String,
    pub origin: Point,
    pub destination: Point,
    pub destination_country: String,
    /// Unix minutes.
    pub collect_at: f64,
    pub deliver_by: f64,
    pub weight_kg: f64,
    pub volume_m3: f64,
    #[serde(default)]
    pub pallets: u32,
    /// Acceptable vehicle types; empty means any.
    #[serde(default)]
    pub vehicle_types: Vec<String>,
    #[serde(default)]
    pub equipment: Vec<String>,
    #[serde(default)]
    pub temp_min_c: Option<f64>,
    #[serde(default)]
    pub temp_max_c: Option<f64>,
    #[serde(default)]
    pub adr: bool,
    #[serde(default)]
    pub price_eur: Option<f64>,
    #[serde(default = "two_hours")]
    pub handling_minutes: f64,
}

fn two_hours() -> f64 {
    120.0
}

#[derive(Clone, Deserialize)]
pub struct Candidate {
    pub id: String,
    pub vehicle_type: String,
    pub at: Point,
    #[serde(default)]
    pub heading_for: Option<Point>,
    #[serde(default)]
    pub preferred_countries: Vec<String>,
    /// Unix minutes.
    pub available_from: f64,
    pub available_until: f64,
    pub weight_kg: f64,
    pub volume_m3: f64,
    pub pallet_places: u32,
    #[serde(default)]
    pub equipment: Vec<String>,
    #[serde(default)]
    pub temp_min_c: Option<f64>,
    #[serde(default)]
    pub temp_max_c: Option<f64>,
    pub consumption_l_100km: f64,
    pub running_cost_eur_km: f64,
    #[serde(default)]
    pub rate_eur_km: f64,
    #[serde(default)]
    pub minimum_charge_eur: f64,
    /// Transparent performance score, 0-100; absent for a carrier without history.
    #[serde(default)]
    pub reliability: Option<f64>,
    #[serde(default)]
    pub road: RoadVehicle,
}

#[derive(Clone, Deserialize)]
#[serde(default)]
pub struct Settings {
    pub fuel_eur_l: f64,
    pub driver_eur_h: f64,
    pub target_margin: f64,
    pub max_empty_km: f64,
    pub weights: Weights,
}

impl Default for Settings {
    fn default() -> Self {
        Self {
            fuel_eur_l: 1.40,
            driver_eur_h: 15.0,
            target_margin: 0.15,
            max_empty_km: 400.0,
            weights: Weights::default(),
        }
    }
}

/// Points available per component. They are scaled to 100 whatever their sum.
#[derive(Clone, Deserialize, Serialize)]
#[serde(default)]
pub struct Weights {
    pub empty_running: f64,
    pub price: f64,
    pub utilisation: f64,
    pub schedule: f64,
    pub reliability: f64,
    pub route: f64,
}

impl Default for Weights {
    fn default() -> Self {
        Self {
            empty_running: 25.0,
            price: 20.0,
            utilisation: 15.0,
            schedule: 15.0,
            reliability: 15.0,
            route: 10.0,
        }
    }
}

#[derive(Deserialize)]
pub struct MatchRequest {
    pub cargo: Vec<Cargo>,
    pub vehicles: Vec<Candidate>,
    #[serde(default)]
    pub settings: Settings,
    /// Best matches kept per cargo.
    #[serde(default = "ten")]
    pub limit: usize,
}

fn ten() -> usize {
    10
}

#[derive(Clone, Debug, Serialize)]
pub struct Component {
    pub name: &'static str,
    pub points: f64,
    pub max: f64,
}

#[derive(Clone, Debug, Serialize)]
pub struct Match {
    pub cargo_id: String,
    pub vehicle_id: String,
    pub score: f64,
    pub components: Vec<Component>,
    pub empty_km: f64,
    pub loaded_km: f64,
    pub driving_minutes: f64,
    pub transit_minutes: f64,
    pub arrive_collection: f64,
    pub arrive_delivery: f64,
    pub slack_minutes: f64,
    pub fuel_cost_eur: f64,
    pub toll_cost_eur: f64,
    pub driver_cost_eur: f64,
    pub vehicle_cost_eur: f64,
    pub operating_cost_eur: f64,
    pub suggested_price_eur: f64,
    /// Offered price, or the suggested one when the listing names none.
    pub price_basis_eur: f64,
    pub estimated_margin_eur: f64,
    pub weight_utilisation: f64,
    pub volume_utilisation: f64,
}

#[derive(Default, Debug, Serialize, PartialEq)]
pub struct Exclusions {
    pub capacity: usize,
    pub vehicle_type: usize,
    pub equipment: usize,
    pub temperature: usize,
    pub availability: usize,
    pub too_far: usize,
    pub too_late: usize,
    pub no_route: usize,
}

#[derive(Serialize)]
pub struct CargoResult {
    pub cargo_id: String,
    pub matches: Vec<Match>,
    pub considered: usize,
    pub excluded: Exclusions,
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Exclusion {
    Capacity,
    VehicleType,
    Equipment,
    Temperature,
    Availability,
    TooFar,
    TooLate,
    NoRoute,
}

pub fn run(network: &Network, request: &MatchRequest) -> Vec<CargoResult> {
    request
        .cargo
        .par_iter()
        .map(|cargo| match_one(network, cargo, request))
        .collect()
}

fn match_one(network: &Network, cargo: &Cargo, request: &MatchRequest) -> CargoResult {
    let outcomes: Vec<Result<Match, Exclusion>> = request
        .vehicles
        .par_iter()
        .map(|v| evaluate(network, cargo, v, &request.settings))
        .collect();
    let mut excluded = Exclusions::default();
    let mut matches = Vec::new();
    for outcome in outcomes {
        match outcome {
            Ok(m) => matches.push(m),
            Err(Exclusion::Capacity) => excluded.capacity += 1,
            Err(Exclusion::VehicleType) => excluded.vehicle_type += 1,
            Err(Exclusion::Equipment) => excluded.equipment += 1,
            Err(Exclusion::Temperature) => excluded.temperature += 1,
            Err(Exclusion::Availability) => excluded.availability += 1,
            Err(Exclusion::TooFar) => excluded.too_far += 1,
            Err(Exclusion::TooLate) => excluded.too_late += 1,
            Err(Exclusion::NoRoute) => excluded.no_route += 1,
        }
    }
    matches.sort_by(|a, b| {
        b.score
            .total_cmp(&a.score)
            .then_with(|| a.vehicle_id.cmp(&b.vehicle_id))
    });
    matches.truncate(request.limit);
    CargoResult {
        cargo_id: cargo.id.clone(),
        matches,
        considered: request.vehicles.len(),
        excluded,
    }
}

/// Checks that need no routing, cheapest first.
fn requirements(cargo: &Cargo, v: &Candidate) -> Result<(), Exclusion> {
    if cargo.weight_kg > v.weight_kg
        || cargo.volume_m3 > v.volume_m3
        || cargo.pallets > v.pallet_places
    {
        return Err(Exclusion::Capacity);
    }
    if !cargo.vehicle_types.is_empty() && !cargo.vehicle_types.contains(&v.vehicle_type) {
        return Err(Exclusion::VehicleType);
    }
    let missing = cargo.equipment.iter().any(|e| !v.equipment.contains(e));
    if missing || (cargo.adr && !v.equipment.iter().any(|e| e == "adr")) {
        return Err(Exclusion::Equipment);
    }
    if cargo.temp_min_c.is_some() || cargo.temp_max_c.is_some() {
        // The unit must be able to hold some temperature inside the cargo's range.
        let wanted = (
            cargo.temp_min_c.unwrap_or(-60.0),
            cargo.temp_max_c.unwrap_or(60.0),
        );
        match (v.temp_min_c, v.temp_max_c) {
            (Some(low), Some(high)) if low <= wanted.1 && high >= wanted.0 => {}
            _ => return Err(Exclusion::Temperature),
        }
    }
    if v.available_from > cargo.collect_at || v.available_until < cargo.collect_at {
        return Err(Exclusion::Availability);
    }
    Ok(())
}

pub fn evaluate(
    network: &Network,
    cargo: &Cargo,
    v: &Candidate,
    s: &Settings,
) -> Result<Match, Exclusion> {
    requirements(cargo, v)?;
    // Straight-line distance is a lower bound, so this never discards a reachable vehicle.
    if v.at.km_to(&cargo.origin) > s.max_empty_km {
        return Err(Exclusion::TooFar);
    }
    let costs = Costs {
        eur_per_km: v.consumption_l_100km / 100.0 * s.fuel_eur_l + v.running_cost_eur_km,
        driver_eur_per_hour: s.driver_eur_h,
    };
    let leg = |from: Point, to: Point| -> Result<Totals, Exclusion> {
        network
            .explore(from, &v.road, Objective::Fastest, &costs)
            .to(to)
            .map(|p| p.totals)
            .ok_or(Exclusion::NoRoute)
    };
    let empty = leg(v.at, cargo.origin)?;
    if empty.km > s.max_empty_km {
        return Err(Exclusion::TooFar);
    }
    let loaded = leg(cargo.origin, cargo.destination)?;

    let approach =
        empty.driving_minutes + empty.ferry_minutes + rest_plan(empty.driving_minutes).rest_minutes;
    let arrive_collection = v.available_from + approach;
    if arrive_collection > cargo.collect_at {
        return Err(Exclusion::TooLate);
    }
    let driving = empty.driving_minutes + loaded.driving_minutes;
    let rest = if cargo.collect_at - arrive_collection >= DAILY_REST_MINUTES {
        // Early enough for a full daily rest before loading: the driver starts afresh.
        rest_plan(loaded.driving_minutes).rest_minutes
    } else {
        // Rest is planned over the whole duty, then the part already taken on the approach is removed.
        rest_plan(driving).rest_minutes - rest_plan(empty.driving_minutes).rest_minutes
    };
    let transit = loaded.driving_minutes + loaded.ferry_minutes + rest;
    let arrive_delivery = cargo.collect_at + cargo.handling_minutes / 2.0 + transit;
    let slack = cargo.deliver_by - arrive_delivery;
    if slack < 0.0 {
        return Err(Exclusion::TooLate);
    }

    let km = empty.km + loaded.km;
    let fuel = km * v.consumption_l_100km / 100.0 * s.fuel_eur_l;
    let toll = empty.toll_eur + loaded.toll_eur;
    let driver = (driving + cargo.handling_minutes) / 60.0 * s.driver_eur_h;
    let vehicle = km * v.running_cost_eur_km;
    let operating = fuel + toll + driver + vehicle;
    let suggested = (operating * (1.0 + s.target_margin))
        .max(v.minimum_charge_eur)
        .max(v.rate_eur_km * loaded.km);
    let price = cargo.price_eur.unwrap_or(suggested);
    let margin = price - operating;

    let share = |part: f64, whole: f64| if whole > 0.0 { part / whole } else { 0.0 };
    let weight_utilisation = share(cargo.weight_kg, v.weight_kg);
    let volume_utilisation = share(cargo.volume_m3, v.volume_m3);

    let w = &s.weights;
    let scale =
        100.0 / (w.empty_running + w.price + w.utilisation + w.schedule + w.reliability + w.route);
    let part = |name, max: f64, value: f64| Component {
        name,
        points: round(max * scale * value.clamp(0.0, 1.0)),
        max: round(max * scale),
    };
    let components = vec![
        // Nothing left once empty kilometres reach half of the loaded distance.
        part(
            "empty_running",
            w.empty_running,
            1.0 - share(empty.km, loaded.km.max(1.0)) / 0.5,
        ),
        // Full points at twice the target margin, none when the job only covers its costs.
        part(
            "price",
            w.price,
            share(margin, operating) / (2.0 * s.target_margin),
        ),
        part(
            "utilisation",
            w.utilisation,
            weight_utilisation.max(volume_utilisation),
        ),
        // Six hours in hand is comfortable.
        part("schedule", w.schedule, slack / 360.0),
        // A carrier without history gets the midpoint rather than a penalty or a bonus.
        part(
            "reliability",
            w.reliability,
            v.reliability.unwrap_or(50.0) / 100.0,
        ),
        part("route", w.route, route_fit(cargo, v)),
    ];
    Ok(Match {
        cargo_id: cargo.id.clone(),
        vehicle_id: v.id.clone(),
        score: round(components.iter().map(|c| c.points).sum::<f64>().min(100.0)),
        components,
        empty_km: round(empty.km),
        loaded_km: round(loaded.km),
        driving_minutes: round(driving),
        transit_minutes: round(transit),
        arrive_collection,
        arrive_delivery,
        slack_minutes: round(slack),
        fuel_cost_eur: cents(fuel),
        toll_cost_eur: cents(toll),
        driver_cost_eur: cents(driver),
        vehicle_cost_eur: cents(vehicle),
        operating_cost_eur: cents(operating),
        suggested_price_eur: cents(suggested),
        price_basis_eur: cents(price),
        estimated_margin_eur: cents(margin),
        weight_utilisation: (weight_utilisation * 1000.0).round() / 1000.0,
        volume_utilisation: (volume_utilisation * 1000.0).round() / 1000.0,
    })
}

/// How well the delivery fits where the carrier wants its vehicle to go.
fn route_fit(cargo: &Cargo, v: &Candidate) -> f64 {
    let preferred = v.preferred_countries.contains(&cargo.destination_country);
    match v.heading_for {
        // Share of the way to the intended destination that the job covers.
        Some(goal) => {
            let whole = v.at.km_to(&goal).max(1.0);
            let covered = 1.0 - cargo.destination.km_to(&goal) / whole;
            if preferred { covered.max(0.7) } else { covered }
        }
        None if preferred => 1.0,
        None if v.preferred_countries.is_empty() => 0.6,
        None => 0.0,
    }
}
