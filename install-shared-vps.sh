#!/usr/bin/env bash
set -euo pipefail

release=shared-vps-preview.4
asset=shared-vps-preview-linux-amd64.tar.gz
url=https://github.com/yjscms/One-components/releases/download/$release
image=shared-vps-preview:$release

fail() { printf '%s\n' "$*" >&2; exit 1; }

if [[ ${1:-} == --help || ${1:-} == -h ]]; then
    printf '%s\n' '用法：sudo bash install-shared-vps.sh -zl 直连域名 -cf CF域名 --upstream 17C回源HTTPS地址' \
        '也可用三个位置参数：直连域名 CF域名 17C回源HTTPS地址'
    exit 0
fi
direct= cf= origin=
if [[ ${1:-} == -* ]]; then
    while (( $# )); do
        flag=$1
        case $flag in
            -zl|--direct) field=direct ;;
            -cf|--cf) field=cf ;;
            --upstream) field=origin ;;
            *) fail "未知参数：$flag" ;;
        esac
        [[ ${2:-} && $2 != -* ]] || fail "$flag 缺少地址。"
        [[ -z ${!field} ]] || fail "$flag 重复填写。"
        printf -v "$field" '%s' "$2"
        shift 2
    done
else
    [[ $# == 3 ]] || fail '请提供直连域名、CF 域名和现有 17C HTTPS 回源。'
    direct=$1 cf=$2 origin=$3
fi
[[ $direct && $cf && $origin ]] || fail '请同时提供 -zl、-cf 和 --upstream。'
direct=${direct,,}
cf=${cf,,}
origin=${origin,,}
origin=${origin%/}
label='[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?'
domain() {
    [[ ${#1} -le 253 && $1 =~ ^($label\.)+$label$ && ${1##*.} =~ [a-z] ]]
}
domain "$direct" && domain "$cf" && [[ $direct != "$cf" ]] ||
    fail '请使用两个不同的完整域名。'
[[ $origin == https://* ]] && domain "${origin#https://}" &&
    [[ ${origin#https://} != "$direct" && ${origin#https://} != "$cf" ]] ||
    fail '回源必须是独立的 HTTPS 域名，不含路径、端口、账号或参数。'

[[ $(uname -s) == Linux && $(uname -m) == x86_64 ]] || fail '本预览镜像支持 Linux amd64。'
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

if ! command -v docker >/dev/null; then
    [[ $EUID == 0 ]] || fail '当前未安装 Docker，请用 sudo bash install-shared-vps.sh 加原参数重试。'
    [[ -r /etc/os-release ]] || fail '无法识别系统，请先安装 Docker Engine 和 Docker Compose。'
    . /etc/os-release
    case ${ID:-} in
        debian|ubuntu) ;;
        *) fail '仅支持在 Debian 或 Ubuntu 上自动安装 Docker。' ;;
    esac
    printf '%s\n' '未找到 Docker，正在使用 Docker 官方安装脚本安装 Engine 和 Compose。'
    curl -fsSL --proto '=https' https://get.docker.com -o "$work/get-docker.sh"
    sh "$work/get-docker.sh" || fail 'Docker 安装失败，请检查上方 apt 错误后重试。'
fi

docker compose version >/dev/null 2>&1 || fail '未找到 Docker Compose 插件，请为当前 Docker 安装 docker-compose-plugin 或 docker-compose-v2 后重试。'
platform=$(docker info --format '{{.OSType}}/{{.Architecture}}') ||
    fail '无法连接 Docker daemon，请确认 Docker 服务已启动，并使用 sudo 或有 Docker 权限的账号运行。'
case $platform in
    linux/x86_64|linux/amd64) ;;
    *) fail 'Docker daemon 必须使用 Linux amd64。' ;;
esac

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
printf '\n%s\n' '后台节点页按栏目填写以下地址'
printf 'Missav 线路：%s  %s\n' "https://$direct/miss" "https://$cf/miss"
printf 'Missav 核心节点：%s\n' "https://$direct/miss"
printf '7mmtv 解析节点：%s  %s\n' "https://$direct/7m/" "https://$cf/7m/"
printf 'Supjav 解析节点：%s  %s\n' "https://$direct/su/" "https://$cf/su/"
printf '17C 本地库：%s  %s\n' "https://$direct/17c" "https://$cf/17c"
