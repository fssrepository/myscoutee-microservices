mod assembly;
mod metrics;
use axum::{Router, middleware, routing::get};
use myscoutee_base::common::bootstrap::{self, Databases, Error, env_or};
use tokio::net::TcpListener;

type Assembly = (
    Router,
    Option<std::sync::Arc<myscoutee_base::domain::accounts::AccountLogin>>,
);

#[tokio::main(flavor = "multi_thread")]
async fn main() -> Result<(), Error> {
    let db = Databases::open()
        .await
        .map_err(|_| "invalid database configuration")?;
    let (routes, identity) = assembly::register(&db).await?;
    let public = TcpListener::bind((
        env_or("SERVER_ADDRESS", "0.0.0.0"),
        env_or("SERVER_PORT", "8080").parse::<u16>()?,
    ))
    .await?;
    let private = TcpListener::bind((
        env_or("MANAGEMENT_SERVER_ADDRESS", "0.0.0.0"),
        env_or("MANAGEMENT_SERVER_PORT", "8081").parse::<u16>()?,
    ))
    .await?;
    bootstrap::start_changes(&db);
    let app = bootstrap::application(routes, assembly::DEFAULT_APK);
    use myscoutee_base::domain::accounts::transport::public_authorization;
    let app = match identity {
        Some(login) => public_authorization::owner(app, login)?,
        None => public_authorization::consumer(app, env!("CARGO_BIN_NAME"))?,
    };
    let app = app.layer(middleware::from_fn(metrics::record));
    let management: Router = bootstrap::health_routes(db).route("/metrics", get(metrics::scrape));
    eprintln!(
        "Application listening on {}, management on {} with {} Tokio workers",
        public.local_addr()?,
        private.local_addr()?,
        tokio::runtime::Handle::current().metrics().num_workers()
    );
    let app = axum::serve(
        public,
        app.into_make_service_with_connect_info::<std::net::SocketAddr>(),
    )
    .with_graceful_shutdown(bootstrap::shutdown());
    let management = axum::serve(private, management).with_graceful_shutdown(bootstrap::shutdown());
    tokio::try_join!(async { app.await }, async { management.await })?;
    Ok(())
}
