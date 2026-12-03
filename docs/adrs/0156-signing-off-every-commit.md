# ADR 0156: Signing Off Every Commit

- Status: Accepted
- Date: 2026-12-02

## Context

Azathoth is MIT-licensed and takes contributions from outside Eldritch,
Inc. A maintainer's approval says a change is good; it cannot say the
change was its author's to give. A contributor could submit code copied
from an employer's codebase or from a project under an incompatible
license, and nothing in the history would say who vouched for it.

Eldritch builds paid products beside Azathoth, and investors, acquirers
and enterprise buyers ask where a project's code came from. Two new
repositories, for tools and workflows, will take community submissions.

## Decision

- **Every commit is signed off.** Its message ends with a
  `Signed-off-by:` line naming its author, as `git commit -s` writes it,
  certifying the [Developer Certificate of Origin](https://developercertificate.org/):
  the contributor wrote the change, or otherwise has the right to submit
  it under Azathoth's license.
- **A commit passes when one sign-off names its author's email,** in any
  case. A merge commit records no change of its own, and Dependabot
  cannot sign off, so neither is checked.
- **CI checks each pull request's commits.** The `sign-off` job runs
  `.github/scripts/check_sign_off.py BASE..HEAD`, which names each commit
  that is not signed off by its author, and how to fix it. Pushes to
  `main` are not checked, so the history before this decision is not
  read.
- **The check is ours.** It is a script in the repository, type-checked
  and tested like the rest of the code.
- **CONTRIBUTING.md says what signing off certifies** and how to sign
  off, or fix a commit that was not.

## Consequences

- Every contribution after this one records who certified it could be
  given.
- A contributor adds `-s` to each commit, or fixes a branch with
  `git rebase --signoff main` and a force-push.
- The tools and workflows repositories start with the same rule and the
  same checker.
- Contributed code stays the contributor's, licensed under MIT. Eldritch
  may use it as MIT allows, which includes paid products, but cannot
  relicense it.

## Alternatives Considered

### A contributor license agreement

A CLA grants Eldritch broader rights, such as relicensing, but asks each
contributor to sign a legal agreement before their first change, and
needs a service to track who has. Azathoth's license already allows what
Eldritch does with it.

### The GitHub DCO app

It checks the same thing, but runs outside the repository, under a third
party's control, and its rules cannot be read or tested here.

### Relying on review alone

A reviewer can judge a change, not where it came from.
