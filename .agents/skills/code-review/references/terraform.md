# Terraform Review Checklist

Domain-specific review checklist for Terraform configurations and Canonical
Juju Terraform modules (`juju` provider) across Identity Team repositories.

## Table of Contents

- [1. State, Lifecycle & Destructive Change Safety](#1-state-lifecycle--destructive-change-safety)
- [2. Secrets & Security Hygiene](#2-secrets--security-hygiene)
- [3. Canonical Juju Charm & Product Module Conventions](#3-canonical-juju-charm--product-module-conventions)
- [4. Variables, Outputs & Version Constraints](#4-variables-outputs--version-constraints)
- [5. Documentation & Cross-Stack Sync](#5-documentation--cross-stack-sync)

---

## 1. State, Lifecycle & Destructive Change Safety

- **Unintended resource replacement / destruction (`🔴 BLOCKING` if unguarded)**:
  - Flag renamed `resource` or `module` addresses or `count` <-> `for_each`
    conversions that lack `moved {}` blocks (which would destroy and recreate
    stateful applications, databases, or Juju applications on upgrade).
  - Flag `for_each = toset(...)` or index-keyed `count` over order-dependent
    lists where inserting/removing an element shifts indexes and recreates
    downstream resources; prefer stable map keys.
  - Check provider attributes that force replacement (such as changing Juju
    application `name`, `model_uuid` / `model`, or storage definitions) without
    migration notes.
- **`for_each` unknown-at-plan-time keys**: Keys in `for_each` must be known
  statically from inputs/locals, not computed resource attributes that only
  resolve during `apply` (causes `Invalid for_each argument` plan failures).

## 2. Secrets & Security Hygiene

- **`sensitive = true` propagation**: Any `variable` or `output` carrying
  passwords, client secrets, TLS keys, tokens, or Juju secret values must set
  `sensitive = true` so values are redacted in plan/apply logs. Note that
  Terraform state still stores sensitive values in cleartext — flag designs
  that generate or embed raw secrets when external secret references or Juju
  secret IDs are supported.
- **No hardcoded credentials or environment endpoints (`🔴 BLOCKING`)**: Flag
  hardcoded passwords, tokens, private keys, internal IPs, or environment-specific
  controller/cloud credentials in `.tf` or committed `.tfvars` files.
- **Least-privilege IAM / network / Juju access**: Flag wildcard network CIDRs
  (`0.0.0.0/0`), overly permissive cloud IAM policies, or world-readable object
  storage ACLs unless explicitly required and justified for public ingress.

## 3. Canonical Juju Charm & Product Module Conventions

When reviewing a Juju charm module (`terraform/` inside a charm repo) or a
product/solution bundle module using the `juju` Terraform provider:

- **Standard charm module interface**:
  - `variables.tf`: Verify standard inputs (`app_name`, `channel`, `config`,
    `constraints`, `model` / `model_uuid`, `revision`, `base`, `units`,
    `storage_directives` or `resources` where applicable) have explicit `type`,
    `description`, sensible defaults, and `nullable = false` where `null` would
    break expressions.
  - `outputs.tf`: Verify standard outputs (`app_name`, `provides`, `requires`)
    accurately map every relation endpoint name defined in `charmcraft.yaml`.
- **`juju_integration` correctness**: In product/bundle modules composing
  multiple charm modules, verify `juju_integration` blocks reference each
  child module's `outputs.app_name` and `outputs.provides.<endpoint>` /
  `outputs.requires.<endpoint>` rather than hardcoding endpoint strings, and
  handle cross-model integrations (`via`, offer URLs) properly.

## 4. Variables, Outputs & Version Constraints

- **Provider & Terraform version constraints (`versions.tf`)**:
  - `required_version` and `required_providers` must specify lower bounds (and
    compatible upper bounds such as `~> 0.x` or `>= 0.14.0, < 2.0.0` per repo
    convention), never unpinned providers.
  - Child reusable modules must **not** declare hardcoded `provider "..." {}`
    configuration blocks or `backend {}` blocks (providers belong in root
    compositions or `tests/`).
- **Input validation**: Variables with constrained domains (channels,
  counts >= 0, enum modes, URL formats) should include `validation {}` blocks
  with clear `error_message` text.

## 5. Documentation & Cross-Stack Sync

- **Charm <-> Terraform contract**: In mixed charm + Terraform repositories,
  check whether new/renamed `charmcraft.yaml` relations, resources, or required
  config options require corresponding updates in `terraform/outputs.tf`,
  `terraform/variables.tf`, or `terraform/main.tf`.
- **Generated / module docs sync**: If `variables.tf` or `outputs.tf` changed
  and the directory contains `README.md` or `.terraform-docs.yaml`, check
  whether input/output tables in `terraform/README.md` were updated to match
  (many repos gate CI on `terraform-docs` diff checks).
