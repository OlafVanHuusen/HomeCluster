#!/usr/bin/env bash
# pvc-load.sh: REPLACE the contents of a PersistentVolumeClaim with a tar file.
#
# Use it to move an app's data into the cluster (first copy, and again right
# before cutover so the last writes on the old host aren't lost).
#
#   pvc-load.sh <namespace> <pvc> <tarfile> [node]
#
# What it does:
#   1. Refuses if any pod is using the PVC. Scale the app to 0 first:
#        kubectl -n <ns> scale deploy/<app> --replicas=0
#      (copying under a running SQLite app = corrupt or lost writes)
#   2. Starts a throwaway busybox pod "pvc-load-<pvc>" with the PVC at /pvc.
#   3. Empties /pvc, then unpacks the tar into it. Empty first because stale
#      SQLite -wal/-shm files next to a fresh app.db can corrupt it.
#   4. Prints file count + one checksum over all files, then deletes the pod.
#      Compare the checksum with the same command on the source host:
#        cd <src> && find . -type f -exec md5sum {} + | LC_ALL=C sort -k2 | md5sum
#      (LC_ALL=C: busybox sorts bytewise; GNU sort in a UTF-8 locale doesn't)
#
# [node]: only matters while the PVC is still unbound (k3s local-path creates
# the volume on the node of the FIRST pod that uses it). Once bound, the
# volume is pinned to its node and the pod lands there by itself.
#
# Making the tar: its top level becomes the PVC root. moodswings example,
# from Git Bash on the PC (the data dirs sit next to each other on the Surface):
#   ssh surface 'sudo tar -C /home/claudedev/.local/share/surfacedump-data/moodswings -cf - data cards' > moodswings.tar
set -euo pipefail

if [[ $# -lt 3 || $# -gt 4 ]]; then
  sed -n '2,10p' "$0"; exit 2
fi
ns=$1 pvc=$2 tarfile=$3 node=${4:-}
pod="pvc-load-$pvc"

[[ -f $tarfile ]] || { echo "no such file: $tarfile" >&2; exit 1; }
kubectl -n "$ns" get pvc "$pvc" >/dev/null

# 1. Any live pod (not finished, not our own leftover) mounting this claim?
users=$(kubectl -n "$ns" get pods -o jsonpath='{range .items[*]}{.metadata.name}{" "}{.status.phase}{" "}{.spec.volumes[*].persistentVolumeClaim.claimName}{"\n"}{end}' \
  | awk -v c="$pvc" -v me="$pod" '$1 != me && $2 != "Succeeded" && $2 != "Failed" { for (i = 3; i <= NF; i++) if ($i == c) print $1 }')
if [[ -n $users ]]; then
  echo "PVC $pvc is in use by: $users -> scale the app to 0 first." >&2; exit 1
fi

# 2. Loader pod. Always deleted on exit, also on errors.
cleanup() { kubectl -n "$ns" delete pod "$pod" --ignore-not-found --wait=false >/dev/null; }
trap cleanup EXIT
cleanup
kubectl -n "$ns" wait --for=delete "pod/$pod" --timeout=60s >/dev/null 2>&1 || true

kubectl apply -f - <<EOF
apiVersion: v1
kind: Pod
metadata:
  name: $pod
  namespace: $ns
  labels:
    app.kubernetes.io/name: pvc-load
spec:
  restartPolicy: Never
${node:+  nodeSelector:
    kubernetes.io/hostname: $node}
  containers:
    - name: shell
      image: busybox:1.37.0
      command: ["sleep", "3600"]   # safety net: exits after an hour anyway
      volumeMounts:
        - name: data
          mountPath: /pvc
  volumes:
    - name: data
      persistentVolumeClaim:
        claimName: $pvc
EOF
kubectl -n "$ns" wait --for=condition=Ready "pod/$pod" --timeout=180s

# 3. Replace contents. `find -mindepth 1 -delete` also removes dotfiles.
kubectl -n "$ns" exec "$pod" -- find /pvc -mindepth 1 -delete
kubectl -n "$ns" exec -i "$pod" -- tar -x -C /pvc < "$tarfile"

# 4. Verify.
echo "--- loaded into $ns/$pvc on node $(kubectl -n "$ns" get pod "$pod" -o jsonpath='{.spec.nodeName}'):"
kubectl -n "$ns" exec "$pod" -- sh -c 'cd /pvc && echo "files: $(find . -type f | wc -l)  size: $(du -sh . | cut -f1)" && echo "checksum: $(find . -type f -exec md5sum {} + | sort -k2 | md5sum | cut -d" " -f1)"'
