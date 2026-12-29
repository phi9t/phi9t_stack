#![doc = include_str!("../README.md")]

use std::net::SocketAddr;
use std::path::PathBuf;
use temporalio_client::{Client, ClientOptions, Connection, ConnectionOptions, Url};
pub use tokeira_engine::EngineListener;
use tokeira_engine::{Engine, TokeiraConfig};
pub use tonic::transport::ServerTlsConfig;

/// Transport, storage and SDK errors keep their underlying causes.
pub type Error = Box<dyn std::error::Error + Send + Sync>;

/// A database and its persistent application identity. This is not an open handle.
pub struct WorkflowStore {
    path: PathBuf,
    instance: String,
}

impl WorkflowStore {
    /// Bind the caller's database path and instance ID without creating any files.
    pub fn new(path: impl Into<PathBuf>, instance: impl Into<String>) -> Self {
        Self {
            path: path.into(),
            instance: instance.into(),
        }
    }

    /// Bootstrap once in an existing private directory. A matching existing
    /// database is checked, never reset. Do not use this to recover a lost file.
    pub fn initialize(&self) -> Result<(), Error> {
        Ok(Engine::initialize_sqlite(&self.path, &self.instance)?)
    }

    /// Check the stopped store exclusively, including its identity and checksum.
    pub fn verify(&self) -> Result<(), Error> {
        Ok(Engine::verify_sqlite(&self.path, &self.instance)?)
    }

    /// Restore existing state, taking exclusive ownership without binding a port.
    pub async fn open(&self) -> Result<WorkflowEngine, Error> {
        let engine =
            Engine::start_with_sqlite(TokeiraConfig::default(), &self.path, &self.instance).await?;
        Ok(WorkflowEngine(engine))
    }
}

/// Running service. The application owns worker registration and effect recovery.
#[must_use = "keep the engine alive until workers have stopped"]
pub struct WorkflowEngine(Engine);

impl WorkflowEngine {
    /// Connect the official Rust SDK in-process in the default namespace.
    pub async fn client(&self) -> Result<Client, Error> {
        let options = ConnectionOptions::new("http://in-process.invalid:7233".parse::<Url>()?)
            .service_override(self.0.service_override())
            .dns_load_balancing(None)
            .build();
        let connection = Connection::connect(options).await?;
        Ok(Client::new(
            connection,
            ClientOptions::new("default").build(),
        )?)
    }

    /// Attach a loopback listener. The application supplies the TLS identity
    /// and client authentication policy and retains the returned listener.
    pub async fn listen_tls(
        &self,
        address: SocketAddr,
        tls: ServerTlsConfig,
    ) -> Result<EngineListener, Error> {
        if !address.ip().is_loopback() {
            return Err("embedded workflow listener requires a loopback IP".into());
        }
        Ok(self.0.listen_tls(address, tls).await?)
    }

    /// Attach an unauthenticated IPv4 loopback listener for local fixtures only.
    #[cfg(feature = "test-loopback")]
    pub async fn listen_for_test(&self, port: u16) -> Result<EngineListener, Error> {
        let address = SocketAddr::from((std::net::Ipv4Addr::LOCALHOST, port));
        Ok(self.0.listen(address).await?)
    }

    /// Stop the service after the application's workers and listeners drain.
    pub async fn shutdown(self) -> Result<(), Error> {
        Ok(self.0.shutdown().await?)
    }
}
