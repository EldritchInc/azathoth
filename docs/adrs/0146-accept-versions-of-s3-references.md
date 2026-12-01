# ADR 0146: Accept Versions of S3 References

- Status: Accepted
- Date: 2026-11-30
- Decided in: #130

## Context

ADR 0108 refused any query on an `s3://` reference, and deferred
`?versionId=`: the digest already records which bytes ran, and a version
would add a second way to name an object before anyone needed one.

The need has come. A reference names an object's current version, so a
request sent twice can read different bytes if the object changed between
the two runs. The digest says which bytes ran, but not which version of the
object they were, and a repeat of the request may not reproduce them.

The resolver already records the version an allowed read returned as the
reference's origin (ADR 0112), so the only gap is that a request cannot name
the version it wants.

## Decision

An `s3://<BUCKET>/<KEY>` reference may carry one `versionId` query:
`s3://<BUCKET>/<KEY>?versionId=<ID>`.

- The query's value, percent-decoded, is the version the ranged GET names,
  as S3's `VersionId`. An S3 version ID may hold a slash or a plus, so a
  request percent-encodes them. Since query decoding treats an unescaped
  `+` as a space, a `versionId` containing whitespace is refused; a literal
  plus must be encoded as `%2B`.
- The allowed locations still check the bucket and key alone. A version
  does not widen or narrow what a worker may read.
- Reading the current object version requires `s3:GetObject`; reading a
  specific version requires `s3:GetObjectVersion` on that object.
- Any other query, an empty `versionId`, a repeated `versionId`, or a
  fragment is refused as `invalid_input`, in one line:

  ```text
  Input s3://azathoth-inputs/requests/review.json?range=0-9 must name an object, with at most a versionId query and no fragment.
  ```

- A version the object does not have, which S3 answers `NoSuchVersion`, is
  refused as `invalid_input` in one line:

  ```text
  Input s3://azathoth-inputs/requests/review.json?versionId=<ID> names a version that does not exist.
  ```

- When S3 answers `InvalidArgument` for a named version, it is refused as
  `invalid_input` in one line:

  ```text
  Input s3://azathoth-inputs/requests/review.json?versionId=<ID> names a version S3 rejected as invalid.
  ```

- The origin recorded is the `VersionId` S3 returned with the bytes, so it
  names exactly the version read. An empty object is read once more,
  plainly, for its version, as ADR 0112 already does, and that read names the
  same version.

The digest is unchanged: it still pins the bytes, and the origin pins the
version they came from.

## Consequences

### Positive

- A request can name the exact version of an object it reads, so a repeat
  of the request reads the same bytes.
- Every resolved input's origin names the version read, which is the
  version that held the bytes.

### Negative

- A version is only addressable in a bucket with versioning enabled. In a
  bucket without it, S3 answers no version, so the origin records none.
- A version that is deleted, or expired by a lifecycle rule, is refused
  rather than read from another version.

## Amends

ADR 0108, which deferred `?versionId=` and refused every query. Its status
records this amendment, and its `s3://` reference rule now allows one
`versionId` query.
