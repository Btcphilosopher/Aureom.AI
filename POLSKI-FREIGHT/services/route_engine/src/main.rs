use axum::{
    Json, Router, extract::State, http::StatusCode, response::IntoResponse, response::Response,
    routing,
};
use route_engine::network::Network;
use route_engine::planner::{OptimiseRequest, PlanRequest, optimise, plan};
use serde_json::json;
use std::sync::Arc;

const MAX_STOPS: usize = 60;

fn refuse(code: &str) -> Response {
    (
        StatusCode::UNPROCESSABLE_ENTITY,
        Json(json!({ "error": code })),
    )
        .into_response()
}

async fn plan_route(
    State(network): State<Arc<Network>>,
    Json(request): Json<PlanRequest>,
) -> Response {
    if !(2..=MAX_STOPS).contains(&request.points.len())
        || !request.points.iter().all(|p| p.is_valid())
    {
        return refuse("invalid_points");
    }
    match plan(&network, &request) {
        Some(options) => Json(json!({ "options": options })).into_response(),
        None => refuse("no_route"),
    }
}

async fn optimise_route(
    State(network): State<Arc<Network>>,
    Json(request): Json<OptimiseRequest>,
) -> Response {
    if !(1..=MAX_STOPS).contains(&request.stops.len())
        || !request.stops.iter().all(|s| s.at.is_valid())
    {
        return refuse("invalid_points");
    }
    // The search is CPU-bound, so it must not occupy an async worker.
    match tokio::task::spawn_blocking(move || optimise(&network, &request)).await {
        Ok(Ok(result)) => Json(result).into_response(),
        Ok(Err(error)) => (
            StatusCode::UNPROCESSABLE_ENTITY,
            Json(json!({ "error": error })),
        )
            .into_response(),
        Err(_) => StatusCode::INTERNAL_SERVER_ERROR.into_response(),
    }
}

#[tokio::main]
async fn main() -> std::io::Result<()> {
    let router = Router::new()
        .route("/health", routing::get(|| async { "ok" }))
        .route("/plan", routing::post(plan_route))
        .route("/optimise", routing::post(optimise_route))
        .with_state(Arc::new(Network::load()));
    route_engine::serve(router, 8082).await
}
