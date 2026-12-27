#!/bin/bash
# Boot unit of pc-run's guest (root): formats the new work disk, starts the agent, turns the guest off after it.
set -uo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C
trap 'systemctl poweroff --force' EXIT
exec >/dev/kmsg 2>&1

# The work disk is the only empty disk of exactly one of these sizes, 32 and 12 GB, see host.ps1; anything else stays untouched. One with
# something on it can be the image itself.
disk=
while read -r name size type; do
    [[ $name =~ ^sd[a-z]$ && $size =~ ^(34359738368|12884901888)$ && $type == disk ]] || continue
    [[ -z $(blkid -p "/dev/$name") ]] || continue
    [[ -z $disk ]] || exit 1
    disk=/dev/$name
done < <(lsblk --bytes --nodeps --noheadings --raw --output NAME,SIZE,TYPE)
[[ -n $disk ]] || exit 1
# With a journal, though nothing here outlives a start: without one ext4 looks at every file deleted in the last minutes, one by one,
# whenever it creates a file. A cut of the power may take it all, so nothing waits for the PC's disk: no barriers.
mkfs.ext4 -q -E lazy_itable_init=1,lazy_journal_init=1,nodiscard "$disk" || exit 1
mkdir -p /srv/pc-run /results
mount -o noatime,nodev,nosuid,discard,barrier=0,data=writeback "$disk" /srv/pc-run || exit 1
install -d -o nobody -g nogroup /srv/pc-run/stores

# No swap to the PC's disk and no autogroup, so the jobs' limits and nice levels hold.
swapoff -a
echo 0 2>/dev/null >/proc/sys/kernel/sched_autogroup_enabled || true
# Some tools reserve more address space than the guest has memory. What a job really uses, its own limit stops.
echo 1 >/proc/sys/vm/overcommit_memory
modprobe hv_sock || exit 1
# The kernel would start apport as root for every crash in a job, whatever the job's limit for core files is.
systemctl stop apport.service
echo core >/proc/sys/kernel/core_pattern
# When the guest runs out of memory, a job ends, not the agent.
echo -1000 >/proc/self/oom_score_adj
# The agent lies beside this file, wherever the image mounts the CD.
python3 -I -B "$(dirname "$(readlink -f "$0")")/agent.py"
