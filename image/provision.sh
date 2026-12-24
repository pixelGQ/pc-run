#!/bin/bash
# Runs once, as root and without a network, in the guest that becomes the base image.
# The first line on the small report disk says how it went; then the guest turns itself off.
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C.UTF-8 DEBIAN_FRONTEND=noninteractive
seed=/run/pc-run-seed
log=/run/pc-run-provision.log
exec >"$log" 2>&1

finish() {
    code=$?
    set +e
    report=$(lsblk --bytes --nodeps --noheadings --raw --output PATH,SIZE,TYPE |
        awk '$2 > 0 && $2 <= 8388608 && $3 == "disk" { print $1 }')
    result=failed
    [[ $code == 0 ]] && result=built
    { echo "PC-RUN-IMAGE $result"; tail -c 60000 "$log"; } | dd of="$report" bs=64K iflag=fullblock conv=fsync,nocreat
    systemctl poweroff
}
trap finish EXIT
set -x

# What Ubuntu's image has to bring along. Nothing is installed, so nothing here depends on the day of the build.
. /etc/os-release
[[ $VERSION_ID == 24.04 ]]
[[ $(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])') == 3.12 ]]
git --version
modinfo --field name hv_sock overlay squashfs isofs

mkdir /opt/node
tar -xJf "$seed/node.tar.xz" -C /opt/node --strip-components=1 --no-same-owner
/opt/node/bin/node --version

# Remote access, updates, and what talks to a cloud.
apt-get purge -y -q --no-auto-remove -o DPkg::Lock::Timeout=300 \
    cloud-init openssh-server openssh-sftp-server walinuxagent snapd unattended-upgrades
groupadd --gid 1000 runner
useradd --uid 1000 --gid 1000 --create-home --shell /bin/bash runner

install -m 0644 "$seed/pc-run.service" "$seed/pc-run.target" /etc/systemd/system/
systemctl daemon-reload
systemctl enable pc-run.service
systemctl set-default pc-run.target
systemctl disable systemd-networkd.service systemd-networkd.socket
systemctl mask timers.target systemd-networkd-wait-online.service

# Ubuntu's menu waits, and talks to a serial port that this guest does not have.
cat >/etc/default/grub.d/90-pc-run.cfg <<'GRUB'
GRUB_CMDLINE_LINUX="console=tty1"
GRUB_TERMINAL=console
GRUB_TIMEOUT_STYLE=hidden
GRUB_TIMEOUT=0
GRUB_RECORDFAIL_TIMEOUT=0
GRUB
update-grub

# What this one boot left behind: keys, network settings with a hardware address, logs, the machine's identity.
# The two services stop first, because they would write their files again on the way down.
systemctl stop systemd-random-seed.service
journalctl --relinquish-var
rm -rf /etc/ssh/ssh_host_* /root/.ssh /etc/cloud /var/lib/cloud /etc/netplan/*.yaml /var/log/journal /var/log/cloud-init* \
    /var/lib/systemd/random-seed /var/lib/systemd/credential.secret /var/lib/waagent /var/cache/pollinate/seeded /etc/sudoers.d/90-cloud-init-users
rm -rf /var/lib/apt/lists/* /var/cache/apt/*.bin /tmp/* /var/tmp/*
find /var/log -type f -exec truncate --size 0 {} +
echo pc-run >/etc/hostname
: >/etc/machine-id
rm -f /var/lib/dbus/machine-id
ln -s /etc/machine-id /var/lib/dbus/machine-id
# No account has a password that works.
[[ -z $(awk -F: '$2 !~ /^[!*]/ { print $1 }' /etc/shadow) ]]
grub-editenv /boot/grub/grubenv unset recordfail
grub-editenv /boot/grub/grubenv unset initrdfail
sync
fstrim --all || true
