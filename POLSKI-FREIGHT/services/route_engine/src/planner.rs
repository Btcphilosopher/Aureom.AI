//! Route comparison and multi-stop optimisation on top of the network.

use crate::network::{Costs, Network, Objective, Point, RestPlan, Totals, Vehicle, rest_plan};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

#[derive(Deserialize)]
pub struct PlanRequest {
    /// Two or more points, visited in order.
    pub points: Vec<Point>,
    #[serde(default)]
    pub vehicle: Vehicle,
    #[serde(default)]
    pub costs: Costs,
}

#[derive(Serialize)]
pub struct Border {
    pub name_pl: String,
    pub name_en: String,
    pub at: Point,
}

#[derive(Serialize)]
pub struct Zone {
    pub name_pl: String,
    pub name_en: String,
    pub min_euro_class: u8,
    pub admitted: bool,
}

#[derive(Serialize)]
pub struct RouteOption {
    pub objective: Objective,
    pub km: f64,
    pub driving_minutes: f64,
    pub ferry_minutes: f64,
    pub toll_eur: f64,
    pub operating_cost_eur: f64,
    pub rest: RestPlan,
    pub total_minutes: f64,
    pub leg_km: Vec<f64>,
    pub leg_minutes: Vec<f64>,
    pub roads: Vec<String>,
    pub km_by_country: BTreeMap<String, f64>,
    pub borders: Vec<Border>,
    pub low_emission_zones: Vec<Zone>,
    pub path: Vec<Point>,
}

pub fn plan(network: &Network, request: &PlanRequest) -> Option<Vec<RouteOption>> {
    [Objective::Fastest, Objective::Shortest, Objective::Cheapest]
        .into_iter()
        .map(|objective| option(network, request, objective))
        .collect()
}

fn option(network: &Network, request: &PlanRequest, objective: Objective) -> Option<RouteOption> {
    let mut totals = Totals::default();
    let (mut leg_km, mut leg_minutes) = (Vec::new(), Vec::new());
    let (mut roads, mut path) = (Vec::<String>::new(), Vec::<Point>::new());
    let mut km_by_country = BTreeMap::<String, f64>::new();
    let (mut border_nodes, mut zone_nodes) = (Vec::new(), Vec::new());
    for pair in request.points.windows(2) {
        let leg = network
            .explore(pair[0], &request.vehicle, objective, &request.costs)
            .to(pair[1])?;
        totals = Totals {
            km: totals.km + leg.totals.km,
            driving_minutes: totals.driving_minutes + leg.totals.driving_minutes,
            ferry_minutes: totals.ferry_minutes + leg.totals.ferry_minutes,
            toll_eur: totals.toll_eur + leg.totals.toll_eur,
        };
        leg_km.push(round(leg.totals.km));
        leg_minutes.push(round(leg.totals.driving_minutes + leg.totals.ferry_minutes));
        for &i in &leg.edges {
            let edge = &network.edges[i];
            if roads.last() != Some(&edge.road) {
                roads.push(edge.road.clone());
            }
            if !edge.is_ferry {
                *km_by_country.entry(edge.country.clone()).or_default() += edge.km;
            }
        }
        for &n in &leg.nodes {
            if network.nodes[n].is_border && !border_nodes.contains(&n) {
                border_nodes.push(n);
            }
        }
        // Trunk roads bypass cities; only a stop inside one enters its low-emission zone.
        for point in pair {
            for (n, node) in network.nodes.iter().enumerate() {
                if node.lez_min_euro.is_some()
                    && node.at.km_to(point) < 8.0
                    && !zone_nodes.contains(&n)
                {
                    zone_nodes.push(n);
                }
            }
        }
        path.extend(network.coordinates(pair[0], &leg, pair[1]));
    }
    path.dedup_by(|a, b| a == b);
    if path.len() == 1 {
        path.push(path[0]);
    }
    let rest = rest_plan(totals.driving_minutes);
    Some(RouteOption {
        objective,
        km: round(totals.km),
        driving_minutes: round(totals.driving_minutes),
        ferry_minutes: round(totals.ferry_minutes),
        toll_eur: cents(totals.toll_eur),
        operating_cost_eur: cents(totals.operating_cost(&request.costs)),
        rest,
        total_minutes: round(totals.driving_minutes + totals.ferry_minutes + rest.rest_minutes),
        leg_km,
        leg_minutes,
        roads,
        km_by_country,
        borders: border_nodes
            .into_iter()
            .map(|n| &network.nodes[n])
            .map(|n| Border {
                name_pl: n.name_pl.clone(),
                name_en: n.name_en.clone(),
                at: n.at,
            })
            .collect(),
        low_emission_zones: zone_nodes
            .into_iter()
            .map(|n| &network.nodes[n])
            .map(|n| {
                let min_euro_class = n.lez_min_euro.unwrap_or(0);
                Zone {
                    name_pl: n.name_pl.clone(),
                    name_en: n.name_en.clone(),
                    min_euro_class,
                    admitted: request.vehicle.euro_class >= min_euro_class,
                }
            })
            .collect(),
        path,
    })
}

#[derive(Deserialize)]
pub struct Stop {
    pub id: String,
    #[serde(flatten)]
    pub at: Point,
    /// Kilograms loaded here; negative when unloading.
    #[serde(default)]
    pub load_kg: f64,
    /// Must be visited after this stop (a delivery after its collection).
    #[serde(default)]
    pub after: Option<String>,
    #[serde(default)]
    pub service_minutes: f64,
    /// Delivery window in minutes from departure.
    #[serde(default)]
    pub open_minute: Option<f64>,
    #[serde(default)]
    pub close_minute: Option<f64>,
}

#[derive(Deserialize)]
pub struct OptimiseRequest {
    pub start: Point,
    /// Return point; equal to `start` for a round trip.
    #[serde(default)]
    pub end: Option<Point>,
    pub stops: Vec<Stop>,
    pub capacity_kg: f64,
    #[serde(default)]
    pub vehicle: Vehicle,
    #[serde(default)]
    pub costs: Costs,
    #[serde(default)]
    pub objective: Objective,
}

#[derive(Serialize)]
pub struct Visit {
    pub id: String,
    pub arrive_minute: f64,
    pub late_minutes: f64,
    pub load_after_kg: f64,
}

#[derive(Serialize)]
pub struct Optimised {
    pub visits: Vec<Visit>,
    pub km: f64,
    pub requested_order_km: Option<f64>,
    pub total_minutes: f64,
    pub toll_eur: f64,
    pub operating_cost_eur: f64,
    pub late_stops: usize,
    /// True when every feasible order was examined, false for the heuristic.
    pub proven_optimal: bool,
}

#[derive(Debug, Serialize, PartialEq)]
#[serde(rename_all = "snake_case")]
pub enum OptimiseError {
    UnknownPredecessor,
    Unreachable,
    Infeasible,
}

struct Problem<'a> {
    request: &'a OptimiseRequest,
    legs: Vec<Vec<Totals>>, // index 0 start, 1..=n stops, n+1 end
    before: Vec<Option<usize>>,
}

struct Evaluation {
    weight: f64,
    totals: Totals,
    visits: Vec<(f64, f64, f64)>,
    minutes: f64,
}

impl Problem<'_> {
    /// None when the order breaks precedence or overloads the vehicle.
    fn evaluate(&self, order: &[usize]) -> Option<Evaluation> {
        let stops = &self.request.stops;
        let mut done = vec![false; stops.len()];
        // Goods delivered without a matching collection are on board at departure.
        let mut load = self.request.initial_load();
        let (mut totals, mut clock, mut driving, mut late) = (Totals::default(), 0.0, 0.0, 0.0);
        let (mut at, mut visits) = (0, Vec::with_capacity(order.len()));
        for &s in order {
            if self.before[s].is_some_and(|b| !done[b]) {
                return None;
            }
            let leg = self.legs[at][s + 1];
            totals = add(totals, leg);
            clock += leg.ferry_minutes
                + leg.driving_minutes
                + rest_plan(driving + leg.driving_minutes).rest_minutes
                - rest_plan(driving).rest_minutes;
            driving += leg.driving_minutes;
            let stop = &stops[s];
            clock = f64::max(clock, stop.open_minute.unwrap_or(0.0));
            let overdue = stop
                .close_minute
                .map_or(0.0, |close| f64::max(clock - close, 0.0));
            late += overdue;
            load += stop.load_kg;
            if load > self.request.capacity_kg + 1e-6 {
                return None;
            }
            visits.push((clock, overdue, load));
            clock += stop.service_minutes;
            done[s] = true;
            at = s + 1;
        }
        if self.request.end.is_some() {
            let leg = self.legs[at][stops.len() + 1];
            totals = add(totals, leg);
            clock += leg.ferry_minutes
                + leg.driving_minutes
                + rest_plan(driving + leg.driving_minutes).rest_minutes
                - rest_plan(driving).rest_minutes;
        }
        let base = match self.request.objective {
            Objective::Shortest => totals.km,
            Objective::Fastest => clock,
            Objective::Cheapest => totals.operating_cost(&self.request.costs),
        };
        // Meeting windows takes priority over any saving in distance.
        Some(Evaluation {
            weight: base + late * 1000.0,
            totals,
            visits,
            minutes: clock,
        })
    }

    fn exhaustive(&self) -> Option<(Vec<usize>, Evaluation)> {
        let mut best: Option<(Vec<usize>, Evaluation)> = None;
        let mut order: Vec<usize> = (0..self.request.stops.len()).collect();
        permute(&mut order, 0, &mut |candidate| {
            if let Some(e) = self.evaluate(candidate)
                && best.as_ref().is_none_or(|(_, b)| e.weight < b.weight)
            {
                best = Some((candidate.to_vec(), e));
            }
        });
        best
    }

    /// Cheapest feasible insertion, then relocate and reverse moves until none improves.
    fn heuristic(&self) -> Option<(Vec<usize>, Evaluation)> {
        let mut order: Vec<usize> = Vec::new();
        let mut pending: Vec<usize> = (0..self.request.stops.len()).collect();
        while !pending.is_empty() {
            let mut choice: Option<(f64, usize, usize)> = None;
            for (k, &s) in pending.iter().enumerate() {
                for position in 0..=order.len() {
                    order.insert(position, s);
                    if let Some(e) = self.evaluate(&order)
                        && choice.is_none_or(|(w, ..)| e.weight < w)
                    {
                        choice = Some((e.weight, k, position));
                    }
                    order.remove(position);
                }
            }
            let (_, k, position) = choice?;
            order.insert(position, pending.remove(k));
        }
        let mut current = self.evaluate(&order)?;
        loop {
            let mut improved = false;
            for i in 0..order.len() {
                for j in 0..order.len() {
                    if i == j {
                        continue;
                    }
                    let mut moved = order.clone();
                    let s = moved.remove(i);
                    moved.insert(j, s);
                    let mut reversed = order.clone();
                    if i < j {
                        reversed[i..=j].reverse();
                    }
                    for candidate in [moved, reversed] {
                        if let Some(e) = self.evaluate(&candidate)
                            && e.weight < current.weight - 1e-9
                        {
                            (order, current, improved) = (candidate, e, true);
                        }
                    }
                }
            }
            if !improved {
                return Some((order, current));
            }
        }
    }
}

impl OptimiseRequest {
    fn initial_load(&self) -> f64 {
        self.stops
            .iter()
            .filter(|s| s.after.is_none() && s.load_kg < 0.0)
            .map(|s| -s.load_kg)
            .sum()
    }
}

/// Above this many stops the exact search gives way to the heuristic.
const EXACT_LIMIT: usize = 8;

pub fn optimise(network: &Network, request: &OptimiseRequest) -> Result<Optimised, OptimiseError> {
    let mut before = Vec::new();
    for stop in &request.stops {
        before.push(match &stop.after {
            None => None,
            Some(id) => Some(
                request
                    .stops
                    .iter()
                    .position(|s| &s.id == id)
                    .ok_or(OptimiseError::UnknownPredecessor)?,
            ),
        });
    }
    let mut points = vec![request.start];
    points.extend(request.stops.iter().map(|s| s.at));
    points.push(request.end.unwrap_or(request.start));
    let legs = points
        .iter()
        .map(|from| {
            let tree = network.explore(*from, &request.vehicle, request.objective, &request.costs);
            points
                .iter()
                .map(|to| tree.to(*to).map(|p| p.totals))
                .collect::<Option<Vec<_>>>()
        })
        .collect::<Option<Vec<_>>>()
        .ok_or(OptimiseError::Unreachable)?;
    let problem = Problem {
        request,
        legs,
        before,
    };
    let given: Vec<usize> = (0..request.stops.len()).collect();
    let requested_order_km = problem.evaluate(&given).map(|e| round(e.totals.km));
    let exact = request.stops.len() <= EXACT_LIMIT;
    let (order, best) = if exact {
        problem.exhaustive()
    } else {
        problem.heuristic()
    }
    .ok_or(OptimiseError::Infeasible)?;
    Ok(Optimised {
        late_stops: best.visits.iter().filter(|v| v.1 > 0.0).count(),
        visits: order
            .iter()
            .zip(&best.visits)
            .map(|(&s, &(arrive, late, load))| Visit {
                id: request.stops[s].id.clone(),
                arrive_minute: round(arrive),
                late_minutes: round(late),
                load_after_kg: round(load),
            })
            .collect(),
        km: round(best.totals.km),
        requested_order_km,
        total_minutes: round(best.minutes),
        toll_eur: cents(best.totals.toll_eur),
        operating_cost_eur: cents(best.totals.operating_cost(&request.costs)),
        proven_optimal: exact,
    })
}

fn permute(items: &mut [usize], from: usize, visit: &mut impl FnMut(&[usize])) {
    if from == items.len() {
        return visit(items);
    }
    for i in from..items.len() {
        items.swap(from, i);
        permute(items, from + 1, visit);
        items.swap(from, i);
    }
}

fn add(a: Totals, b: Totals) -> Totals {
    Totals {
        km: a.km + b.km,
        driving_minutes: a.driving_minutes + b.driving_minutes,
        ferry_minutes: a.ferry_minutes + b.ferry_minutes,
        toll_eur: a.toll_eur + b.toll_eur,
    }
}

pub fn round(v: f64) -> f64 {
    (v * 10.0).round() / 10.0
}

pub fn cents(v: f64) -> f64 {
    (v * 100.0).round() / 100.0
}
