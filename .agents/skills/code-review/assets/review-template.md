<!-- OPENCODE_CODE_REVIEW -->
## 🤖 Automated Code Review

**Verdict:** `<APPROVE | COMMENT | REQUEST_CHANGES>` · **Stacks:** `<e.g. Juju Charm, Python, Terraform>`

### Summary

<2–4 concise sentences summarizing what the changes accomplish and the overall risk and merge readiness.>

### Findings Summary

| Severity | Count |
| --- | --- |
| 🔴 BLOCKING | `<N>` |
| 🟠 IMPORTANT | `<N>` |
| 🟡 SUGGESTION | `<N>` |

### Findings

<!--
Formatting rules when populating this template:
- Keep the mandatory marker on line 1 verbatim; remove this instructional comment block.
- Omit any severity subsection whose count is 0.
- If total findings across all severities is 0, replace everything under `### Findings` with: `No issues found.`
-->

#### 🔴 BLOCKING

1. **`<path>:<line>` — <Short issue title>**
   - **What:** <Exact defect observed at the cited file and line.>
   - **Why:** <Concrete impact — runtime failure, security exposure, data loss, or broken contract.>
   - **Fix:**

     ```<lang>
     <minimal concrete fix snippet>
     ```

#### 🟠 IMPORTANT

1. **`<path>:<line>` — <Short issue title>**
   - **What:** <Exact gap or risk observed at the cited file and line.>
   - **Why:** <Concrete maintainability, operational, test-coverage, or documentation impact.>
   - **Fix:**

     ```<lang>
     <minimal concrete fix snippet or test case outline>
     ```

#### 🟡 SUGGESTION

1. **`<path>:<line>` — <Short issue title>**
   - **What:** <Specific improvement opportunity.>
   - **Why:** <Clarity, idiomatic usage, or minor efficiency benefit.>
   - **Fix:** `<inline fix or short snippet>`

<details>
<summary>Review Scope & Checklist</summary>

- **Base → Head:** `<base_ref>` → `<head_sha_short>`
- **Files Reviewed:** `<reviewed_count>` changed (`<skipped_count>` vendored/generated skipped)
- **Checklists Applied:** `<comma-separated list of reference files consulted, or Cross-Cutting Only>`

</details>
