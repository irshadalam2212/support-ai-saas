#!/usr/bin/env bash
# One-time setup of a fresh Ubuntu 24.04 server. Safe to run again.
#
#   sudo bash bootstrap.sh "ssh-ed25519 AAAA... deploy-key-comment"
#
# The argument is the PUBLIC half of the key GitHub Actions uses to deploy.
set -euo pipefail

if [[ $EUID -ne 0 ]]; then echo "Run with sudo." >&2; exit 1; fi
DEPLOY_KEY="${1:-}"
if [[ -z "$DEPLOY_KEY" ]]; then echo "Usage: sudo bash bootstrap.sh \"<public key>\"" >&2; exit 1; fi

export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get upgrade -y
apt-get install -y docker.io docker-compose-v2 ufw fail2ban unattended-upgrades curl

# --- Swap: a 1 GB machine needs it for the occasional large PDF ---
if ! swapon --show | grep -q /swapfile; then
  fallocate -l 2G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi
echo 'vm.swappiness=20' > /etc/sysctl.d/99-swappiness.conf
sysctl -p /etc/sysctl.d/99-swappiness.conf

# --- Docker: rotate container logs so they cannot fill the disk ---
mkdir -p /etc/docker
cat > /etc/docker/daemon.json <<'JSON'
{ "log-driver": "json-file", "log-opts": { "max-size": "10m", "max-file": "3" } }
JSON
systemctl enable --now docker
systemctl restart docker

# --- The deploy user: can run docker, cannot sudo, logs in with a key only ---
if ! id deploy >/dev/null 2>&1; then useradd --create-home --shell /bin/bash deploy; fi
usermod -aG docker deploy
install -d -m 700 -o deploy -g deploy /home/deploy/.ssh
touch /home/deploy/.ssh/authorized_keys
grep -qxF "$DEPLOY_KEY" /home/deploy/.ssh/authorized_keys || echo "$DEPLOY_KEY" >> /home/deploy/.ssh/authorized_keys
chmod 600 /home/deploy/.ssh/authorized_keys
chown deploy:deploy /home/deploy/.ssh/authorized_keys
install -d -m 750 -o deploy -g deploy /opt/supportai

# --- SSH: keys only, no root login ---
cat > /etc/ssh/sshd_config.d/99-hardening.conf <<'SSH'
PasswordAuthentication no
PermitRootLogin no
SSH
systemctl reload ssh

# --- Firewall (the AWS security group is the first layer; this is the second) ---
ufw default deny incoming
ufw default allow outgoing
ufw allow 22/tcp
ufw allow 80/tcp
ufw allow 443/tcp
ufw --force enable

# --- Automatic security updates and brute-force protection ---
dpkg-reconfigure -f noninteractive unattended-upgrades
systemctl enable --now fail2ban

echo
echo "Done. Next: copy .env to /opt/supportai/.env as the deploy user (chmod 600)."
