//! The strategic road network: loading, snapping arbitrary points to it, and shortest paths.

use serde::{Deserialize, Serialize};
use std::cmp::Ordering;
use std::collections::{BinaryHeap, HashMap};

/// Embedded so that both engines always agree on distances.
const NETWORK: &str = include_str!("../../../database/reference/road_network.json");

/// Ratio of road to straight-line distance on local access roads.
const CIRCUITY: f64 = 1.3;
const ACCESS_SPEED_KMH: f64 = 50.0;

#[derive(Clone, Copy, Debug, Serialize, Deserialize, PartialEq)]
pub struct Point {
    pub lat: f64,
    pub lon: f64,
}

impl Point {
    pub fn is_valid(&self) -> bool {
        (-90.0..=90.0).contains(&self.lat) && (-180.0..=180.0).contains(&self.lon)
    }

    pub fn km_to(&self, other: &Point) -> f64 {
        let (a, b) = (self.lat.to_radians(), other.lat.to_radians());
        let half_lat = (b - a) / 2.0;
        let half_lon = (other.lon - self.lon).to_radians() / 2.0;
        let h = half_lat.sin().powi(2) + a.cos() * b.cos() * half_lon.sin().powi(2);
        2.0 * 6371.0 * h.sqrt().min(1.0).asin()
    }
}

#[derive(Deserialize)]
struct RawNode {
    code: String,
    name_pl: String,
    name_en: String,
    country: String,
    kind: String,
    lat: f64,
    lon: f64,
    lez_min_euro: Option<u8>,
}

#[derive(Deserialize)]
struct RawEdge {
    from: String,
    to: String,
    km: f64,
    kind: String,
    country: String,
    road: String,
    speed_kmh: f64,
    toll_eur_km: f64,
    fixed_eur: f64,
    minutes: Option<f64>,
    max_weight_t: Option<f64>,
    max_height_m: Option<f64>,
}

#[derive(Deserialize)]
struct RawNetwork {
    nodes: Vec<RawNode>,
    edges: Vec<RawEdge>,
}

pub struct Node {
    pub name_pl: String,
    pub name_en: String,
    pub country: String,
    pub is_border: bool,
    pub at: Point,
    pub lez_min_euro: Option<u8>,
}

pub struct Edge {
    pub a: usize,
    pub b: usize,
    pub km: f64,
    pub is_ferry: bool,
    pub country: String,
    pub road: String,
    minutes: f64,
    toll_eur_km: f64,
    fixed_eur: f64,
    max_weight_t: Option<f64>,
    max_height_m: Option<f64>,
}

pub struct Network {
    pub nodes: Vec<Node>,
    pub edges: Vec<Edge>,
    adjacent: Vec<Vec<usize>>,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(default)]
pub struct Vehicle {
    pub gross_weight_t: f64,
    pub height_m: f64,
    pub euro_class: u8,
}

impl Default for Vehicle {
    fn default() -> Self {
        Self {
            gross_weight_t: 40.0,
            height_m: 4.0,
            euro_class: 6,
        }
    }
}

#[derive(Clone, Debug, Deserialize)]
#[serde(default)]
pub struct Costs {
    /// Fuel plus distance-related vehicle cost.
    pub eur_per_km: f64,
    pub driver_eur_per_hour: f64,
}

impl Default for Costs {
    fn default() -> Self {
        Self {
            eur_per_km: 0.70,
            driver_eur_per_hour: 15.0,
        }
    }
}

#[derive(Clone, Copy, Debug, Default, Deserialize, Serialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum Objective {
    Shortest,
    #[default]
    Fastest,
    Cheapest,
}

#[derive(Clone, Copy, Debug, Default, Serialize)]
pub struct Totals {
    pub km: f64,
    pub driving_minutes: f64,
    pub ferry_minutes: f64,
    pub toll_eur: f64,
}

impl Totals {
    fn plus(self, o: Totals) -> Totals {
        Totals {
            km: self.km + o.km,
            driving_minutes: self.driving_minutes + o.driving_minutes,
            ferry_minutes: self.ferry_minutes + o.ferry_minutes,
            toll_eur: self.toll_eur + o.toll_eur,
        }
    }

    pub fn operating_cost(&self, costs: &Costs) -> f64 {
        self.km * costs.eur_per_km
            + self.driving_minutes / 60.0 * costs.driver_eur_per_hour
            + self.toll_eur
    }

    fn weight(&self, objective: Objective, costs: &Costs) -> f64 {
        match objective {
            Objective::Shortest => self.km,
            Objective::Fastest => self.driving_minutes + self.ferry_minutes,
            Objective::Cheapest => self.operating_cost(costs),
        }
    }

    fn access(km: f64) -> Totals {
        Totals {
            km,
            driving_minutes: km / ACCESS_SPEED_KMH * 60.0,
            ..Totals::default()
        }
    }
}

/// One way of joining the network from an arbitrary point.
struct Access {
    node: usize,
    totals: Totals,
    /// The edge travelled part-way, if the point lies along one.
    edge: Option<usize>,
}

pub struct Path {
    pub totals: Totals,
    pub nodes: Vec<usize>,
    pub edges: Vec<usize>,
}

/// The cheapest known way to reach every node from one origin.
pub struct Tree<'a> {
    network: &'a Network,
    vehicle: &'a Vehicle,
    objective: Objective,
    costs: &'a Costs,
    origin: Point,
    best: Vec<Option<(f64, Totals, Option<usize>)>>,
}

struct Visit(f64, usize);
impl PartialEq for Visit {
    fn eq(&self, other: &Self) -> bool {
        self.cmp(other) == Ordering::Equal
    }
}
impl Eq for Visit {}
impl PartialOrd for Visit {
    fn partial_cmp(&self, other: &Self) -> Option<Ordering> {
        Some(self.cmp(other))
    }
}
impl Ord for Visit {
    fn cmp(&self, other: &Self) -> Ordering {
        other.0.total_cmp(&self.0) // reversed: smallest cost first
    }
}

impl Network {
    pub fn load() -> Network {
        let raw: RawNetwork = serde_json::from_str(NETWORK).expect("bundled road network is valid");
        let index: HashMap<String, usize> = raw
            .nodes
            .iter()
            .enumerate()
            .map(|(i, n)| (n.code.clone(), i))
            .collect();
        let nodes: Vec<Node> = raw
            .nodes
            .into_iter()
            .map(|n| Node {
                is_border: n.kind == "border_crossing",
                at: Point {
                    lat: n.lat,
                    lon: n.lon,
                },
                name_pl: n.name_pl,
                name_en: n.name_en,
                country: n.country,
                lez_min_euro: n.lez_min_euro,
            })
            .collect();
        let mut adjacent = vec![Vec::new(); nodes.len()];
        let edges: Vec<Edge> = raw
            .edges
            .into_iter()
            .enumerate()
            .map(|(i, e)| {
                let (a, b) = (index[&e.from], index[&e.to]);
                adjacent[a].push(i);
                adjacent[b].push(i);
                Edge {
                    a,
                    b,
                    km: e.km,
                    is_ferry: e.kind == "f",
                    minutes: e.minutes.unwrap_or(e.km / e.speed_kmh * 60.0),
                    country: e.country,
                    road: e.road,
                    toll_eur_km: e.toll_eur_km,
                    fixed_eur: e.fixed_eur,
                    max_weight_t: e.max_weight_t,
                    max_height_m: e.max_height_m,
                }
            })
            .collect();
        Network {
            nodes,
            edges,
            adjacent,
        }
    }

    fn admits(&self, edge: &Edge, vehicle: &Vehicle) -> bool {
        edge.max_weight_t
            .is_none_or(|max| vehicle.gross_weight_t <= max)
            && edge.max_height_m.is_none_or(|max| vehicle.height_m <= max)
    }

    fn edge_totals(&self, edge: &Edge, vehicle: &Vehicle, share: f64) -> Totals {
        // Distance tolls apply above 3.5 t; lighter lorries pay a reduced rate.
        let toll_factor = match vehicle.gross_weight_t {
            t if t <= 3.5 => 0.0,
            t if t <= 12.0 => 0.6,
            _ => 1.0,
        };
        let minutes = edge.minutes * share;
        Totals {
            // A ferry crossing adds time and a fare, not kilometres on the vehicle.
            km: if edge.is_ferry { 0.0 } else { edge.km * share },
            driving_minutes: if edge.is_ferry { 0.0 } else { minutes },
            ferry_minutes: if edge.is_ferry { minutes } else { 0.0 },
            toll_eur: edge.km * share * edge.toll_eur_km * toll_factor + edge.fixed_eur * share,
        }
    }

    fn access(&self, p: &Point, vehicle: &Vehicle) -> Vec<Access> {
        let mut near: Vec<(f64, usize)> = self
            .nodes
            .iter()
            .enumerate()
            .map(|(i, n)| (p.km_to(&n.at), i))
            .collect();
        near.sort_by(|a, b| a.0.total_cmp(&b.0));
        if near[0].0 < 3.0 {
            return vec![Access {
                node: near[0].1,
                totals: Totals::default(),
                edge: None,
            }];
        }
        let mut found: Vec<Access> = near
            .iter()
            .take(3)
            .map(|&(km, node)| Access {
                node,
                totals: Totals::access(km * CIRCUITY),
                edge: None,
            })
            .collect();
        // A vehicle under way is usually part-way along an edge.
        let along = self
            .edges
            .iter()
            .enumerate()
            .filter(|(_, e)| !e.is_ferry && self.admits(e, vehicle))
            .map(|(i, e)| {
                let (share, off) = project(p, &self.nodes[e.a].at, &self.nodes[e.b].at);
                (off, share, i)
            })
            .min_by(|a, b| a.0.total_cmp(&b.0));
        if let Some((off, share, i)) = along
            && off < 25.0
        {
            let edge = &self.edges[i];
            let side = Totals::access(off * CIRCUITY);
            found.push(Access {
                node: edge.a,
                totals: self.edge_totals(edge, vehicle, share).plus(side),
                edge: Some(i),
            });
            found.push(Access {
                node: edge.b,
                totals: self.edge_totals(edge, vehicle, 1.0 - share).plus(side),
                edge: Some(i),
            });
        }
        found
    }

    /// Dijkstra from one point to the whole network.
    pub fn explore<'a>(
        &'a self,
        origin: Point,
        vehicle: &'a Vehicle,
        objective: Objective,
        costs: &'a Costs,
    ) -> Tree<'a> {
        let mut best: Vec<Option<(f64, Totals, Option<usize>)>> = vec![None; self.nodes.len()];
        let mut queue = BinaryHeap::new();
        for access in self.access(&origin, vehicle) {
            let weight = access.totals.weight(objective, costs);
            if best[access.node].is_none_or(|(w, ..)| weight < w) {
                best[access.node] = Some((weight, access.totals, None));
                queue.push(Visit(weight, access.node));
            }
        }
        while let Some(Visit(weight, node)) = queue.pop() {
            let (known, totals, _) = best[node].expect("queued nodes have a cost");
            if weight > known {
                continue;
            }
            for &i in &self.adjacent[node] {
                let edge = &self.edges[i];
                if !self.admits(edge, vehicle) {
                    continue;
                }
                let next = if edge.a == node { edge.b } else { edge.a };
                let next_totals = totals.plus(self.edge_totals(edge, vehicle, 1.0));
                let next_weight = next_totals.weight(objective, costs);
                if best[next].is_none_or(|(w, ..)| next_weight < w) {
                    best[next] = Some((next_weight, next_totals, Some(i)));
                    queue.push(Visit(next_weight, next));
                }
            }
        }
        Tree {
            network: self,
            vehicle,
            objective,
            costs,
            origin,
            best,
        }
    }

    pub fn coordinates(&self, from: Point, path: &Path, to: Point) -> Vec<Point> {
        let mut line = vec![from];
        line.extend(path.nodes.iter().map(|&n| self.nodes[n].at));
        line.push(to);
        line.dedup_by(|a, b| a.km_to(b) < 0.5);
        if line.len() == 1 {
            line.push(to);
        }
        line
    }
}

impl Tree<'_> {
    pub fn to(&self, destination: Point) -> Option<Path> {
        let direct_km = self.origin.km_to(&destination);
        let mut chosen: Option<(f64, Totals, Option<usize>)> = None;
        // Short hops do not need the trunk network.
        if direct_km < 40.0 {
            let totals = Totals::access(direct_km * CIRCUITY);
            chosen = Some((totals.weight(self.objective, self.costs), totals, None));
        }
        for access in self.network.access(&destination, self.vehicle) {
            // Arriving over an edge and turning back along it is never sensible.
            if let Some((_, _, Some(last))) = self.best[access.node]
                && access.edge == Some(last)
            {
                continue;
            }
            if let Some((_, totals, _)) = self.best[access.node] {
                let totals = totals.plus(access.totals);
                let weight = totals.weight(self.objective, self.costs);
                if chosen.is_none_or(|(w, ..)| weight < w) {
                    chosen = Some((weight, totals, Some(access.node)));
                }
            }
        }
        let (_, totals, end) = chosen?;
        let (mut nodes, mut edges) = (Vec::new(), Vec::new());
        let mut cursor = end;
        while let Some(node) = cursor {
            nodes.push(node);
            cursor = self.best[node].and_then(|(_, _, via)| via).map(|i| {
                edges.push(i);
                let edge = &self.network.edges[i];
                if edge.a == node { edge.b } else { edge.a }
            });
        }
        nodes.reverse();
        edges.reverse();
        Some(Path {
            totals,
            nodes,
            edges,
        })
    }
}

/// Position of `p` along segment a-b (0..=1) and its distance from the segment in km.
fn project(p: &Point, a: &Point, b: &Point) -> (f64, f64) {
    let scale = p.lat.to_radians().cos();
    let (bx, by) = ((b.lon - a.lon) * scale, b.lat - a.lat);
    let (px, py) = ((p.lon - a.lon) * scale, p.lat - a.lat);
    let share = ((px * bx + py * by) / (bx * bx + by * by)).clamp(0.0, 1.0);
    let foot = Point {
        lat: a.lat + (b.lat - a.lat) * share,
        lon: a.lon + (b.lon - a.lon) * share,
    };
    (share, p.km_to(&foot))
}

/// The regular daily rest of Regulation (EC) 561/2006.
pub const DAILY_REST_MINUTES: f64 = 660.0;

/// Adds the breaks and daily rests that Regulation (EC) 561/2006 requires of a single
/// driver: 45 minutes after 4.5 h of driving and 11 h after 9 h. Planning aid only; it
/// starts from a rested driver and does not use reduced rests or extended days.
#[derive(Clone, Copy, Debug, Serialize, PartialEq)]
pub struct RestPlan {
    pub breaks: u32,
    pub daily_rests: u32,
    pub rest_minutes: f64,
}

pub fn rest_plan(driving_minutes: f64) -> RestPlan {
    let blocks = ((driving_minutes / 270.0).ceil() as u32).saturating_sub(1);
    let daily_rests = blocks / 2; // every second 4.5 h block ends the 9 h driving day
    let breaks = blocks - daily_rests;
    RestPlan {
        breaks,
        daily_rests,
        rest_minutes: f64::from(breaks) * 45.0 + f64::from(daily_rests) * DAILY_REST_MINUTES,
    }
}
