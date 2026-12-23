# Route and matching engines: one image, the command selects which one runs.
FROM rust:1-slim-trixie AS build
WORKDIR /src
COPY database/reference/road_network.json database/reference/road_network.json
COPY services/Cargo.toml services/Cargo.lock services/
COPY services/route_engine services/route_engine
COPY services/matching_engine services/matching_engine
RUN cd services && cargo build --release --locked --bins

FROM debian:trixie-slim
COPY --from=build /src/services/target/release/route_engine /src/services/target/release/matching_engine /usr/local/bin/
USER 10001
CMD ["route_engine"]
