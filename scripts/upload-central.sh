#!/bin/bash
# Zips the signed Maven bundle (build/bundle) and uploads it to the Maven Central Portal as a
# user-managed deployment: Central validates it, and nothing is public until the owner presses
# Publish in the portal. Needs CENTRAL_TOKEN_USER and CENTRAL_TOKEN_PASS (a Central user token).
#   scripts/upload-central.sh <deployment name>
set -euo pipefail
name="${1:?deployment name}"
root="$(cd "$(dirname "$0")/.." && pwd)"
bundle="$root/build/central-bundle.zip"

[ -d "$root/build/bundle/io" ] || { echo "no bundle: run publishReleasePublicationToBundleRepository first" >&2; exit 1; }
missing=$(find "$root/build/bundle" -type f \( -name '*.aar' -o -name '*.pom' -o -name '*.jar' -o -name '*.module' \) \
  -exec sh -c 'for f; do [ -f "$f.asc" ] || echo "$f"; done' sh {} +)
[ -z "$missing" ] || { echo "unsigned files:" >&2; echo "$missing" >&2; exit 1; }

rm -f "$bundle"
# Central builds maven-metadata.xml itself.
(cd "$root/build/bundle" && zip -qr "$bundle" io -x '*maven-metadata.xml*')
auth=$(printf '%s:%s' "$CENTRAL_TOKEN_USER" "$CENTRAL_TOKEN_PASS" | base64 -w0)
id=$(curl -fsS -X POST -H "Authorization: Bearer $auth" -F "bundle=@$bundle" \
  "https://central.sonatype.com/api/v1/publisher/upload?name=$(printf '%s' "$name" | jq -sRr @uri)&publishingType=USER_MANAGED")
echo "deployment $id"

for _ in $(seq 60); do
  state=$(curl -fsS -X POST -H "Authorization: Bearer $auth" \
    "https://central.sonatype.com/api/v1/publisher/status?id=$id" | jq -r .deploymentState)
  echo "state: $state"
  case "$state" in
    VALIDATED) echo "Validated. Review and press Publish at https://central.sonatype.com/publishing/deployments"; exit 0 ;;
    FAILED) curl -fsS -X POST -H "Authorization: Bearer $auth" \
              "https://central.sonatype.com/api/v1/publisher/status?id=$id" | jq .errors; exit 1 ;;
  esac
  sleep 10
done
echo "still validating; check the portal" >&2
exit 1
