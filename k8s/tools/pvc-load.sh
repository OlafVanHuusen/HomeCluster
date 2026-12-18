#!/usr/bin/env bash
# pvc-load.sh: load a tar(.gz) archive into an EMPTY PersistentVolumeClaim.
# Never deletes anything: to replace an app's data, give it a fresh claim
# first (KNOWLEDGE §8 "Restore drill / restoring a PVC backup").
#
#   bash pvc-load.sh [--node NODE] [--expect DIR,DIR] [--check-only] <namespace> <pvc> <archive>
#
#   archive       .tar, .tar.gz or .tgz; its top level becomes the PVC root
#   --node        node for the volume; required while the PVC is unbound
#                 (local-path creates the folder where the first pod runs)
#   --expect      top-level folders that must be in the archive (data,cards)
#   --check-only  validate the archive locally, touch nothing in the cluster
#
# Order: 1. validate offline (gzip, full tar read, safe paths, expected
# folders, SQLite integrity_check, checksum + owners of an extracted copy);
# 2. refuse if a pod uses the claim; 3. loader pod via `kubectl create` (an
# existing loader = another run -> refuse); 4. refuse if the claim isn't
# empty; 5. stream + unpack; 6. compare checksum, file count and owners.
# Run from WSL (needs GNU tar, python3, kubectl).
set -euo pipefail

node="" expect="" check_only=0
while [[ $# -gt 0 && $1 == --* ]]; do
  case $1 in
    --node) node=$2; shift 2 ;;
    --expect) expect=$2; shift 2 ;;
    --check-only) check_only=1; shift ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
  esac
done
if [[ $# -ne 3 ]]; then
  sed -n '2,13p' "$0"; exit 2
fi
ns=$1 pvc=$2 archive=$3
pod="pvc-load-$pvc"

die() { echo "REFUSED: $*" >&2; exit 1; }
step() { echo "--- $*"; }

[[ -f $archive ]] || die "no such file: $archive"
case $archive in
  *.tar.gz|*.tgz) gz=1 ;;
  *.tar) gz=0 ;;
  *) die "archive must end in .tar, .tar.gz or .tgz" ;;
esac
tarz=(); [[ $gz == 1 ]] && tarz=(-z)

work=$(mktemp -d)
created=0
cleanup() {
  rm -rf "$work"
  if [[ $created == 1 ]]; then
    kubectl -n "$ns" delete pod "$pod" --grace-period=1 --wait=true --timeout=60s >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT

# 1. Offline validation.
step "validating $archive"
if [[ $gz == 1 ]]; then gzip -t "$archive" || die "gzip stream is damaged"; fi
tar "${tarz[@]}" --numeric-owner -tvf "$archive" > "$work/listing" || die "tar can't read the whole archive"
tar "${tarz[@]}" -tf "$archive" > "$work/names"
[[ -s $work/names ]] || die "archive is empty"
if grep -qE '^/|(^|/)\.\.(/|$)' "$work/names"; then
  die "archive has absolute or '..' paths"
fi
tops=$(sed -E 's#^\./##; s#/.*##' "$work/names" | grep -v '^$' | sort -u | tr '\n' ' ')
echo "top level: $tops"
if [[ -n $expect ]]; then
  for d in ${expect//,/ }; do
    [[ " $tops " == *" $d "* ]] || die "expected folder '$d' missing"
  done
fi

mkdir "$work/x"
tar "${tarz[@]}" -xf "$archive" -C "$work/x" --no-same-owner
want_files=$(cd "$work/x" && find . -type f | wc -l)
want_sum=$(cd "$work/x" && find . -type f -exec md5sum {} + | LC_ALL=C sort -k2 | md5sum | cut -d' ' -f1)
want_owners=$(awk '$1 ~ /^-/ { print $2 }' "$work/listing" | sort | uniq -c | awk '{ print $2 "x" $1 }' | tr '\n' ' ')
echo "files: $want_files  owners: $want_owners checksum: $want_sum"

dbs=$(cd "$work/x" && find . -type f \( -name '*.db' -o -name '*.sqlite' -o -name '*.sqlite3' \) | grep -v '/backups/' || true)
for db in $dbs; do
  r=$(python3 -c 'import sqlite3,sys; print(sqlite3.connect(sys.argv[1]).execute("pragma integrity_check").fetchone()[0])' "$work/x/$db") ||
    die "SQLite can't open $db"
  [[ $r == ok ]] || die "SQLite integrity_check $db: $r"
  echo "sqlite ok: $db"
done

if [[ $check_only == 1 ]]; then
  echo "archive OK (--check-only, cluster not touched)"; exit 0
fi

# 2. Claim, node and users.
echo "cluster: $(kubectl config current-context) $(kubectl config view --minify -o jsonpath='{.clusters[0].cluster.server}')"
pv=$(kubectl -n "$ns" get pvc "$pvc" -o jsonpath='{.spec.volumeName}') || die "PVC $ns/$pvc not found"
if [[ -n $pv ]]; then
  pv_node=$(kubectl get pv "$pv" -o jsonpath='{.spec.nodeAffinity.required.nodeSelectorTerms[0].matchExpressions[0].values[0]}')
  [[ -z $node || $node == "$pv_node" ]] || die "PVC is bound to a volume on $pv_node, not $node"
  node=$pv_node
else
  [[ -n $node ]] || die "PVC is unbound: pass --node so the volume lands where you want it"
fi
users() {
  kubectl -n "$ns" get pods -o jsonpath='{range .items[*]}{.metadata.name}{" "}{.status.phase}{" "}{.spec.volumes[*].persistentVolumeClaim.claimName}{"\n"}{end}' |
    awk -v c="$pvc" -v me="$pod" '$1 != me && $2 != "Succeeded" && $2 != "Failed" { for (i = 3; i <= NF; i++) if ($i == c) print $1 }'
}
u=$(users); [[ -z $u ]] || die "PVC is in use by: $u (scale the app to 0)"

# 3. Loader pod = lock.
step "loader pod $pod on $node"
kubectl create -f - <<EOF || die "could not create $pod (another load running, or a leftover: check it, then delete it by hand)"
apiVersion: v1
kind: Pod
metadata:
  name: $pod
  namespace: $ns
  labels:
    app.kubernetes.io/name: pvc-load
spec:
  restartPolicy: Never
  activeDeadlineSeconds: 3600
  nodeSelector:
    kubernetes.io/hostname: $node
  containers:
    - name: shell
      image: busybox:1.37.0
      command: ["sleep", "3600"]
      volumeMounts:
        - name: data
          mountPath: /pvc
  volumes:
    - name: data
      persistentVolumeClaim:
        claimName: $pvc
EOF
created=1
kubectl -n "$ns" wait --for=condition=Ready "pod/$pod" --timeout=180s >/dev/null

# 4. Only into an empty claim.
first=$(kubectl -n "$ns" exec "$pod" -- find /pvc -mindepth 1 -maxdepth 1 | head -3)
[[ -z $first ]] || die "claim is not empty ($(echo $first)): load only into a fresh claim"

# 5. Unpack.
step "unpacking"
kubectl -n "$ns" exec -i "$pod" -- tar "${tarz[@]}" -xf - -C /pvc < "$archive"

# 6. Verify against the local copy.
got=$(kubectl -n "$ns" exec "$pod" -- sh -c 'cd /pvc &&
  echo "$(find . -type f | wc -l)" &&
  find . -type f -exec md5sum {} + | sort -k2 | md5sum | cut -d" " -f1 &&
  find . -type f -exec stat -c "%u/%g" {} + | sort | uniq -c | awk "{ print \$2 \"x\" \$1 }" | tr "\n" " "')
got_files=$(sed -n 1p <<<"$got") got_sum=$(sed -n 2p <<<"$got") got_owners=$(sed -n 3p <<<"$got")
echo "loaded: files $got_files  owners: $got_owners checksum: $got_sum"
if [[ $got_files != "$want_files" || $got_sum != "$want_sum" || $got_owners != "$want_owners" ]]; then
  echo "MISMATCH: the claim now holds a broken copy. Don't start the app on it; delete and recreate the claim." >&2
  exit 1
fi
u=$(users); [[ -z $u ]] || echo "WARNING: $u started using the claim during the load" >&2
echo "OK: $ns/$pvc on $node matches the archive"
