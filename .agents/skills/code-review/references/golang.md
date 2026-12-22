# Go Review Checklist

Domain-specific review checklist for Go services, identity/authentication
components, operators, and libraries across Canonical Identity Team
repositories.

## Table of Contents

- [1. Context Propagation & Lifecycle](#1-context-propagation--lifecycle)
- [2. Error Handling & Nil Safety](#2-error-handling--nil-safety)
- [3. Concurrency, Goroutines & Synchronization](#3-concurrency-goroutines--synchronization)
- [4. Security, HTTP & Identity Domain Checks](#4-security-http--identity-domain-checks)
- [5. Idiomatic Design & Testing](#5-idiomatic-design--testing)

---

## 1. Context Propagation & Lifecycle

- **`context.Context` first parameter**: Blocking, I/O, DB, HTTP, and RPC
  functions must accept `ctx context.Context` as their first parameter and pass
  it downstream (`http.NewRequestWithContext`, `db.QueryContext`, `exec.CommandContext`).
- **Never store `context.Context` in structs**: Pass `ctx` per call; do not
  replace a caller's request context with `context.Background()` / `context.TODO()`
  mid-request unless intentionally detaching bounded background work.
- **`defer cancel()`**: Every `context.WithTimeout`, `WithDeadline`, or
  `WithCancel` must pair immediately with `defer cancel()` on all return paths
  to avoid timer/context leaks.

## 2. Error Handling & Nil Safety

- **No ignored errors**: Flag discarded errors (`_ = ...` or omitted assignment),
  especially on `rows.Err()` after `rows.Next()`, `json.Unmarshal`,
  `io.Copy`, and `Close()` on writable files/streams/transactions.
- **Error wrapping & inspection**: Wrap errors with context (`fmt.Errorf("fetch client %s: %w", id, err)`)
  without leaking secrets, and inspect with `errors.Is` / `errors.As` rather
  than string matching or direct `==` on wrapped errors.
- **Typed-nil interface trap (`🔴 BLOCKING`)**: Returning a concrete nil pointer
  (`var p *MyErr = nil; return p`) into an `error` or interface return type
  produces a non-nil interface (`err != nil` evaluates `true`). Ensure explicit
  `return nil`.
- **Nil pointer / slice / map dereferences**: Check pointer fields on decoded
  JSON/YAML/protobuf structs, writes to uninitialized `nil` maps, and out-of-bounds
  slice indexing before access.

## 3. Concurrency, Goroutines & Synchronization

- **Goroutine leak prevention**: Every spawned `go func()` must have a clear
  termination path (context cancellation, closed channel, bounded worker pool)
  and lifecycle synchronization (`sync.WaitGroup` or `errgroup.Group`). Flag
  unbounded goroutine creation per request or slice element without concurrency
  limits.
- **Data races (`🔴 BLOCKING`)**: Flag unsynchronized concurrent reads/writes to
  maps, slices, struct fields, or package globals. Verify `sync.Mutex` /
  `sync.RWMutex` is never copied by value (`func (s State)` instead of
  `func (s *State)`) and `Unlock()` is deferred or guaranteed on early returns.
- **Channel safety**: Ensure only the sender closes a channel, sends on
  unbuffered channels cannot block forever when a receiver exits early on error
  (use `errgroup` + `ctx.Done()` `select`), and `time.After` is not allocated
  inside hot `select` loops.

## 4. Security, HTTP & Identity Domain Checks

- **Constant-time secret comparison (`🔴 BLOCKING` when auth-critical)**: Compare
  HMACs, API keys, client secrets, CSRF tokens, and recovery codes with
  `subtle.ConstantTimeCompare` / `hmac.Equal`, never `==`.
- **TLS & crypto defaults**: Flag `tls.Config{InsecureSkipVerify: true}` outside
  explicitly isolated test helpers, `math/rand` used for security tokens (must
  use `crypto/rand`), or weak/deprecated hash/cipher primitives.
- **HTTP server & client hardening**:
  - `http.Server` must configure `ReadHeaderTimeout` (and appropriate
    `ReadTimeout` / `WriteTimeout` / `IdleTimeout`) to mitigate Slowloris.
  - `http.DefaultClient` has no timeout (`Timeout: 0`); outbound clients must
    set explicit timeouts and `defer resp.Body.Close()` *after* checking
    `err != nil`, bounding `io.ReadAll` with `io.LimitReader` /
    `http.MaxBytesReader` on untrusted bodies.
- **Auth / OAuth2 / OIDC / SAML flows**: Verify redirect URI validation (exact
  match, no open redirects), `state`/`nonce`/PKCE verification, JWT `alg` /
  `iss` / `aud` / `exp` validation, and strict tenant/subject authorization
  checks before returning or mutating identity resources.
- **SQL & command execution**: Require parameterized SQL queries (never
  `fmt.Sprintf` with user input) and `exec.CommandContext` with separate args
  rather than `sh -c` interpolation.

## 5. Idiomatic Design & Testing

- **Consumer-side interfaces**: Define small interfaces where consumed rather
  than exporting large Java-style interfaces next to concrete implementations,
  unless implementing a pluggable SPI.
- **Table-driven tests & race safety**: Prefer table-driven `t.Run(...)`
  subtests, `t.Helper()` on test helpers, `t.Cleanup(...)` for teardown, and
  deterministic synchronization (channels/mocks) instead of `time.Sleep` in
  unit tests.
