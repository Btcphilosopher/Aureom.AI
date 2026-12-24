use axum::{
    Json, Router, extract::DefaultBodyLimit, extract::State, http::StatusCode,
    response::IntoResponse, response::Response, routing,
};
use matching_engine::{MatchRequest, run};
use route_engine::network::Network;
use serde_json::json;
use std::sync::Arc;

async fn match_freight(
    State(network): State<Arc<Network>>,
    Json(request): Json<MatchRequest>,
) -> Response {
    let points_valid = request
        .cargo
        .iter()
        .all(|c| c.origin.is_valid() && c.destination.is_valid())
        && request.vehicles.iter().all(|v| v.at.is_valid());
    if !points_valid {
        return (
            StatusCode::UNPROCESSABLE_ENTITY,
            Json(json!({ "error": "invalid_points" })),
        )
            .into_response();
    }
    match tokio::task::spawn_blocking(move || run(&network, &request)).await {
        Ok(results) => Json(json!({ "results": results })).into_response(),
        Err(_) => StatusCode::INTERNAL_SERVER_ERROR.into_response(),
    }
}

#[tokio::main]
async fn main() -> std::io::Result<()> {
    let router = Router::new()
        .route("/health", routing::get(|| async { "ok" }))
        .route("/match", routing::post(match_freight))
        .layer(DefaultBodyLimit::max(32 * 1024 * 1024))
        .with_state(Arc::new(Network::load()));
    route_engine::serve(router, 8081).await
}
