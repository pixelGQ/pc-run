#!/bin/bash
# launch.sh on the CD of the proof: started by the finished image's own boot unit, it looks at what a job relies on
# and writes the answers to the small report disk. It ends without turning the guest off: that is the unit's work.
set -uo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C.UTF-8
text=/run/pc-run-check.txt
failed=0

check() { # name, then a command that has to succeed
    local name=$1 answer
    shift
    if answer=$("$@" 2>&1); then
        echo "ok    $name${answer:+: ${answer//$'\n'/ | }}"
    else
        echo "WRONG $name${answer:+: ${answer//$'\n'/ | }}"
        failed=1
    fi
}
empty() { local answer; answer=$("$@" 2>&1); echo "$answer"; [[ -z $answer ]]; }

release() { . /etc/os-release; echo "$PRETTY_NAME, $(uname -r)"; [[ $VERSION_ID == 24.04 ]]; }
seed() { findmnt --noheadings --output FSTYPE,OPTIONS /run/pc-run-seed | tee /dev/stderr | grep -q '^iso9660 *ro,'; }
account() { [[ $(getent passwd 1000) == runner:x:1000:1000:*:/home/runner:/bin/bash && $(stat -c %U:%G /home/runner) == runner:runner ]]; }
as_runner() { setpriv --reuid runner --regid runner --init-groups --no-new-privs "$@"; }
python() { as_runner python3 --version | tee /dev/stderr | grep -q '^Python 3\.12\.'; }
secure_boot() { [[ $(od -An -t u1 -j 4 -N 1 /sys/firmware/efi/efivars/SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c) -eq 1 ]]; }
sockets() {
    if [[ $(systemd-detect-virt) == microsoft ]]; then modprobe hv_sock; else modinfo --field name hv_sock; echo "not on Hyper-V"; fi
}
sandbox() {
    systemd-run --quiet --pipe --wait --collect --expand-environment=no --property=ProtectSystem=strict \
        --property=PrivateNetwork=true --property=PrivateDevices=true --property=MemoryMax=200M \
        --property=SystemCallFilter=~io_uring_setup /usr/bin/unshare --pid --fork --kill-child --mount-proc /bin/true
}
tools() { type -P blkid lsblk mkfs.ext4 setpriv systemd-run tar unshare >/dev/null; }
passwords() { awk -F: '$2 !~ /^[!*]/ { print $1 }' /etc/shadow; }
# systemd itself makes an empty /root/.ssh at every boot.
removed() { type -P sshd cloud-init waagent snap; find /etc/ssh/ssh_host_* /etc/cloud /home/*/.ssh /root/.ssh -type f 2>/dev/null; }
# The unit that runs this script is the only one that may still be on its way.
waiting() { systemctl list-jobs --no-legend | grep -v ' pc-run\.\(service\|target\) '; }

{
    check "Ubuntu" release
    check "CD at /run/pc-run-seed, read-only" seed
    check "account runner, 1000:1000" account
    check "git" as_runner git --version
    check "python" python
    check "node" as_runner /opt/node/bin/node --version
    check "npm" as_runner /opt/node/bin/node /opt/node/bin/npm --version
    check "tools" tools
    check "overlay" modprobe overlay
    check "squashfs" modprobe squashfs
    check "Hyper-V sockets" sockets
    check "sandbox of systemd" sandbox
    check "Secure Boot is on" secure_boot
    check "no network card" empty find /sys/class/net -mindepth 1 -not -name lo -printf '%f\n'
    check "no ssh server, cloud-init, agent or keys" empty removed
    check "no password" empty passwords
    check "no timer" empty systemctl list-timers --no-legend
    check "nothing waits" empty waiting
    check "nothing failed" empty systemctl list-units --failed --no-legend --plain
    echo "      seconds from the kernel's start to here: $(cut -d. -f1 /proc/uptime)"
} >"$text"

result=proven
[[ $failed == 0 ]] || result=wrong
report=$(lsblk --bytes --nodeps --noheadings --raw --output PATH,SIZE,TYPE |
    awk '$2 > 0 && $2 <= 8388608 && $3 == "disk" { print $1 }')
{ echo "PC-RUN-IMAGE $result"; cat "$text"; } | dd of="$report" bs=64K iflag=fullblock conv=fsync,nocreat
