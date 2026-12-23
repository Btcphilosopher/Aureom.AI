FROM rust:1-slim-bookworm AS build
WORKDIR /src
COPY Cargo.toml Cargo.lock ./
COPY src ./src
RUN cargo build --release --locked

FROM gcr.io/distroless/cc-debian12:nonroot
COPY --from=build /src/target/release/ledger-engine /ledger-engine
EXPOSE 9100
ENTRYPOINT ["/ledger-engine"]
CMD ["serve"]
