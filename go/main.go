// The assembly build links this host with the selected product registration.
package main

import (
	"cmp"
	"context"
	"errors"
	"log"
	"net"
	"net/http"
	"os"
	"time"

	"github.com/fssrepository/myscoutee-base/server/go/common/bootstrap"
	accounts "github.com/fssrepository/myscoutee-base/server/go/domain/accounts/controller"
	authority "github.com/fssrepository/myscoutee-base/server/go/domain/accounts/transport"
)

type assembly struct{ identity *accounts.Auth }

func (a *assembly) serve(ctx context.Context, app *http.Server, health http.Handler) error {
	var wrapped http.Handler
	var err error
	if a.identity != nil {
		wrapped, err = authority.Owner(app.Handler, a.identity)
	} else {
		wrapped, err = authority.Consumer(ctx, serviceName, app.Handler)
	}
	if err != nil {
		return err
	}
	app.Handler = wrapped
	var metrics requestMetrics
	app.Handler = metrics.handler(app.Handler)
	app.Addr = net.JoinHostPort(os.Getenv("SERVER_ADDRESS"), cmp.Or(os.Getenv("SERVER_PORT"), "8080"))
	public, err := net.Listen("tcp", app.Addr)
	if err != nil {
		return err
	}
	defer public.Close()
	private, err := net.Listen("tcp", net.JoinHostPort(os.Getenv("MANAGEMENT_SERVER_ADDRESS"), cmp.Or(os.Getenv("MANAGEMENT_SERVER_PORT"), "8081")))
	if err != nil {
		return err
	}
	defer private.Close()
	mux := http.NewServeMux()
	mux.Handle("GET /health", health)
	mux.HandleFunc("GET /metrics", metrics.write)
	management := &http.Server{Handler: mux, ReadHeaderTimeout: 5 * time.Second, WriteTimeout: 10 * time.Second}
	results := make(chan error, 2)
	go func() { results <- app.Serve(public) }()
	go func() { results <- management.Serve(private) }()
	log.Printf("Application listening on %s, management on %s", public.Addr(), private.Addr())
	remaining := 2
	select {
	case <-ctx.Done():
	case err = <-results:
		remaining--
	}
	deadline, stop := context.WithTimeout(context.Background(), 15*time.Second)
	defer stop()
	for _, s := range []*http.Server{management, app} {
		if e := s.Shutdown(deadline); e != nil {
			_ = s.Close()
			err = errors.Join(err, e)
		}
	}
	for ; remaining > 0; remaining-- {
		if e := <-results; !errors.Is(e, http.ErrServerClosed) {
			err = errors.Join(err, e)
		}
	}
	return err
}
func main() {
	a := new(assembly)
	if err := bootstrap.RunWithServer(defaultAPK, a.serve, a.register); err != nil {
		log.Fatal(err)
	}
}
