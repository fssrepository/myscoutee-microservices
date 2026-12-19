use axum::{extract::Request, middleware::Next, response::Response};
use std::{
    fmt::Write,
    sync::{
        OnceLock,
        atomic::{AtomicU64, Ordering::Relaxed},
    },
    time::Instant,
};

const LIMITS_MS: [u64; 19] = [
    1, 2, 5, 10, 20, 30, 50, 75, 100, 150, 200, 300, 500, 750, 1000, 2000, 5000, 10000, 30000,
];
#[derive(Default)]
struct Histogram {
    buckets: [AtomicU64; LIMITS_MS.len() + 1],
    ns: AtomicU64,
}
static STATUS: [OnceLock<Histogram>; 500] = [const { OnceLock::new() }; 500];

pub async fn record(request: Request, next: Next) -> Response {
    let start = Instant::now();
    let response = next.run(request).await;
    let code = response.status().as_u16() as usize;
    if let Some(slot) = STATUS.get(code - 100) {
        let h = slot.get_or_init(Histogram::default);
        let ns = start.elapsed().as_nanos() as u64;
        let bucket = LIMITS_MS.partition_point(|limit| ns > limit * 1_000_000);
        h.ns.fetch_add(ns, Relaxed);
        h.buckets[bucket].fetch_add(1, Relaxed);
    }
    response
}

pub async fn scrape() -> String {
    let mut out = String::from("# TYPE http_server_requests_seconds histogram\n");
    for (index, slot) in STATUS.iter().enumerate() {
        let Some(h) = slot.get() else { continue };
        let code = index + 100;
        let mut count = 0;
        for (bucket, limit) in LIMITS_MS.iter().enumerate() {
            count += h.buckets[bucket].load(Relaxed);
            writeln!(
                out,
                "http_server_requests_seconds_bucket{{status=\"{code}\",le=\"{}\"}} {count}",
                *limit as f64 / 1000.
            )
            .unwrap();
        }
        count += h.buckets[LIMITS_MS.len()].load(Relaxed);
        writeln!(
            out,
            "http_server_requests_seconds_bucket{{status=\"{code}\",le=\"+Inf\"}} {count}"
        )
        .unwrap();
        writeln!(
            out,
            "http_server_requests_seconds_count{{status=\"{code}\"}} {count}"
        )
        .unwrap();
        writeln!(
            out,
            "http_server_requests_seconds_sum{{status=\"{code}\"}} {}",
            h.ns.load(Relaxed) as f64 / 1e9
        )
        .unwrap();
    }
    out
}
