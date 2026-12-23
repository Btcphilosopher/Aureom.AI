//! Connections. TLS is used unless the server is on this machine or the URL says sslmode=disable.
use postgres::{Client, Config, NoTls};
use std::error::Error;
use std::sync::Arc;

pub type Res<T> = Result<T, Box<dyn Error + Send + Sync>>;

pub fn connect(url: &str) -> Res<Client> {
    let mut config: Config = url.parse()?;
    config.application_name("ledger-engine");
    if config.get_ssl_mode() == postgres::config::SslMode::Disable || !url.contains("sslmode=") {
        let local = config.get_hosts().iter().all(|h| match h {
            postgres::config::Host::Tcp(name) => name == "localhost" || name == "127.0.0.1",
            #[cfg(unix)]
            postgres::config::Host::Unix(_) => true,
        });
        if local || url.contains("sslmode=disable") {
            return Ok(config.connect(NoTls)?);
        }
    }
    let mut roots = rustls::RootCertStore::empty();
    for cert in rustls_native_certs::load_native_certs().certs {
        roots.add(cert)?;
    }
    #[allow(deprecated)] // the ring provider keeps the build free of C toolchains; a post-quantum provider can be swapped in here
    let tls = rustls::ClientConfig::builder_with_provider(Arc::new(rustls::crypto::ring::default_provider()))
        .with_safe_default_protocol_versions()?
        .with_root_certificates(roots)
        .with_no_client_auth();
    config.ssl_mode(postgres::config::SslMode::Require);
    Ok(config.connect(tokio_postgres_rustls::MakeRustlsConnect::new(tls))?)
}
