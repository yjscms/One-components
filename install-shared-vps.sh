#!/usr/bin/env bash
set -euo pipefail

release=shared-vps-preview.1
asset=shared-vps-preview-linux-amd64.tar.gz
url=https://github.com/yjscms/One-components/releases/download/$release
image=shared-vps-preview:$release

fail() { printf '%s\n' "$*" >&2; exit 1; }

if [[ ${1:-} == --help ]]; then
    printf '%s\n' '用法：bash install-shared-vps.sh 直连域名 CF域名 17C回源HTTPS地址'
    exit 0
fi
[[ $# == 3 ]] || fail '请提供直连域名、CF 域名和现有 17C HTTPS 回源。'
direct=${1,,}
cf=${2,,}
origin=${3%/}
origin=${origin,,}
label='[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?'
domain() {
    [[ ${#1} -le 253 && $1 =~ ^($label\.)+$label$ && ${1##*.} =~ [a-z] ]]
}
domain "$direct" && domain "$cf" && [[ $direct != "$cf" ]] ||
    fail '请使用两个不同的完整域名。'
[[ $origin == https://* ]] && domain "${origin#https://}" &&
    [[ ${origin#https://} != "$direct" && ${origin#https://} != "$cf" ]] ||
    fail '回源必须是独立的 HTTPS 域名，不含路径、端口、账号或参数。'

docker compose version >/dev/null || fail '请先安装 Docker Compose v2。'
[[ $(docker info --format '{{.OSType}}/{{.Architecture}}') == linux/x86_64 ]] ||
    fail '本预览镜像支持 Linux amd64。'
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
curl -fsSL --proto '=https' "$url/$asset" -o "$work/$asset"
curl -fsSL --proto '=https' "$url/$asset.sha256" -o "$work/$asset.sha256"
read -r digest _ < "$work/$asset.sha256"
[[ $digest =~ ^[a-f0-9]{64}$ ]] || fail '镜像校验文件无效。'
printf '%s  %s\n' "$digest" "$work/$asset" | sha256sum --check --status ||
    fail '镜像 SHA-256 校验失败。'
docker load --input "$work/$asset"
docker image tag shared-vps-preview:local "$image"

export SHARED_IMAGE=$image DIRECT_DOMAIN=$direct CF_DOMAIN=$cf LIBRARY_ORIGIN=$origin
docker compose -p one-components-shared-vps -f - up -d --no-build --pull never <<'YAML'
services:
  shared-vps:
    image: ${SHARED_IMAGE}
    init: true
    restart: unless-stopped
    environment:
      DIRECT_DOMAIN: ${DIRECT_DOMAIN}
      CF_DOMAIN: ${CF_DOMAIN}
      LIBRARY_ORIGIN: ${LIBRARY_ORIGIN}
    ports:
      - "80:80"
      - "443:443"
    volumes:
      - caddy-data:/data
      - caddy-config:/config
    logging:
      driver: local
      options:
        max-size: "5m"
        max-file: "2"

volumes:
  caddy-data:
  caddy-config:
YAML
printf '%s\n' "https://$direct/miss" "https://$cf/miss" \
    "https://$direct/su/" "https://$cf/su/" "https://$direct/7m/" "https://$cf/7m/" \
    "https://$direct/17c" "https://$cf/17c"
