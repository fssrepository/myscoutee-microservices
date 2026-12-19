package main

import (
	"fmt"
	"net/http"
	"sync/atomic"
	"time"
)

// All series have bounded cardinality. Prometheus assigns the service label.
var limitsMs = [...]int64{1, 2, 5, 10, 20, 30, 50, 75, 100, 150, 200, 300, 500, 750, 1000, 2000, 5000, 10000, 30000}

type histogram struct {
	buckets [len(limitsMs) + 1]atomic.Uint64
	ns      atomic.Uint64
}
type requestMetrics struct {
	status [500]atomic.Pointer[histogram]
}
type recorder struct {
	http.ResponseWriter
	code int
}

func (r *recorder) Unwrap() http.ResponseWriter { return r.ResponseWriter }
func (r *recorder) WriteHeader(code int) {
	if r.code == 0 && (code >= 200 || code == 101) {
		r.code = code
	}
	r.ResponseWriter.WriteHeader(code)
}
func (r *recorder) Write(data []byte) (int, error) {
	if r.code == 0 {
		r.code = http.StatusOK
	}
	return r.ResponseWriter.Write(data)
}
func (r *recorder) Flush() { _ = http.NewResponseController(r.ResponseWriter).Flush() }
func (m *requestMetrics) handler(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		begin := time.Now()
		rw := &recorder{ResponseWriter: w}
		next.ServeHTTP(rw, r)
		code := rw.code
		if code == 0 {
			code = http.StatusOK
		}
		if code < 100 || code > 599 {
			return
		}
		slot := &m.status[code-100]
		hist := slot.Load()
		if hist == nil {
			slot.CompareAndSwap(nil, new(histogram))
			hist = slot.Load()
		}
		elapsed := time.Since(begin)
		i := 0
		for i < len(limitsMs) && elapsed > time.Duration(limitsMs[i])*time.Millisecond {
			i++
		}
		hist.ns.Add(uint64(elapsed))
		hist.buckets[i].Add(1)
	})
}
func (m *requestMetrics) write(w http.ResponseWriter, _ *http.Request) {
	w.Header().Set("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
	fmt.Fprintln(w, "# TYPE http_server_requests_seconds histogram")
	for i := range m.status {
		hist := m.status[i].Load()
		if hist == nil {
			continue
		}
		var count uint64
		for b, limit := range limitsMs {
			count += hist.buckets[b].Load()
			fmt.Fprintf(w, "http_server_requests_seconds_bucket{status=\"%d\",le=\"%g\"} %d\n", i+100, float64(limit)/1000, count)
		}
		count += hist.buckets[len(limitsMs)].Load()
		fmt.Fprintf(w, "http_server_requests_seconds_bucket{status=\"%d\",le=\"+Inf\"} %d\n", i+100, count)
		fmt.Fprintf(w, "http_server_requests_seconds_count{status=\"%d\"} %d\n", i+100, count)
		fmt.Fprintf(w, "http_server_requests_seconds_sum{status=\"%d\"} %g\n", i+100, float64(hist.ns.Load())/1e9)
	}
}
