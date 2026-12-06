#!/usr/bin/env bash
set -euo pipefail

release=shared-vps-preview.6
asset=shared-vps-preview-linux-amd64.tar.gz
url=https://github.com/yjscms/One-components/releases/download/$release
image=shared-vps-preview:$release

fail() { printf '%s\n' "$*" >&2; exit 1; }
info() { printf '%s\n' "$*" >&2; }

if [[ ${1:-} == --help || ${1:-} == -h ]]; then
    printf '%s\n' '用法：sudo bash install-shared-vps.sh -zl 直连域名 -cf CF域名 --upstream 17C回源HTTPS地址' \
        '也可用三个位置参数：直连域名 CF域名 17C回源HTTPS地址' \
        '可选 --no-network-tuning，跳过 BBR 和 TCP 调优'
    exit 0
fi
direct= cf= origin=
network_tuning=1
if [[ $# != 0 && $1 != -* ]]; then
    [[ $# -ge 3 ]] || fail '请提供直连域名、CF 域名和现有 17C HTTPS 回源。'
    direct=$1 cf=$2 origin=$3
    shift 3
fi
while (( $# )); do
    flag=$1
    case $flag in
        -zl|--direct) field=direct ;;
        -cf|--cf) field=cf ;;
        --upstream) field=origin ;;
        --no-network-tuning) network_tuning=0; shift; continue ;;
        *) fail "未知参数：$flag" ;;
    esac
    [[ ${2:-} && $2 != -* ]] || fail "$flag 缺少地址。"
    [[ -z ${!field} ]] || fail "$flag 重复填写。"
    printf -v "$field" '%s' "$2"
    shift 2
done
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

declare -A container_sysctls=()
host_sysctls=()

apply_host_sysctl() {
    local key=$1 value=$2
    if sysctl -w "$key=$value" >/dev/null 2>&1 &&
        [[ $(sysctl -n "$key" 2>/dev/null | awk '{$1=$1;print}') == "$value" ]]; then
        host_sysctls+=("$key = $value")
        info "[网络] 宿主机 $key = $value"
    else
        info "[网络] 宿主机无法应用 $key，继续部署"
        return 1
    fi
}

prepare_container_sysctl() {
    local key=$1 value=$2 actual
    if actual=$(docker run --rm --network none --sysctl "$key=$value" \
        --entrypoint cat "$image" "/proc/sys/${key//./\/}" 2>/dev/null) &&
        [[ $(awk '{$1=$1;print}' <<<"$actual") == "$value" ]]; then
        container_sysctls["$key"]=$value
    else
        info "[网络] 容器不支持 $key，跳过该项"
    fi
}

tune_buffers() {
    local key=$1 current value first middle last extra
    if ! current=$(sysctl -n "$key" 2>/dev/null); then
        info "[TCP] 跳过不可用参数 $key"
        return
    fi
    if [[ $key == net.core.* ]]; then
        [[ $current =~ ^[0-9]+$ ]] || return 0
        value=$(( current > buffer_max ? current : buffer_max ))
        apply_host_sysctl "$key" "$value" || true
    else
        read -r first middle last extra <<<"$current"
        [[ $first =~ ^[0-9]+$ && $middle =~ ^[0-9]+$ && $last =~ ^[0-9]+$ && -z $extra ]] || return 0
        value="$first $middle $(( last > buffer_max ? last : buffer_max ))"
        apply_host_sysctl "$key" "$value" || true
        prepare_container_sysctl "$key" "$value"
    fi
}

configure_network() {
    local endpoint=${DOCKER_HOST:-} module_loaded=0 mem_kib
    if [[ -n ${DOCKER_CONTEXT:-} || -z $endpoint ]]; then
        endpoint=$(docker context inspect --format '{{.Endpoints.docker.Host}}' 2>/dev/null) || endpoint=
    fi
    if [[ $EUID != 0 || $endpoint != unix://* ]] || ! command -v sysctl >/dev/null; then
        info '[网络] 调优需要 root、本机 Docker 和 sysctl，本次跳过'
        return
    fi

    if command -v modprobe >/dev/null && modprobe tcp_bbr 2>/dev/null; then
        module_loaded=1
    fi
    if sysctl -n net.ipv4.tcp_available_congestion_control 2>/dev/null | grep -qw bbr; then
        apply_host_sysctl net.core.default_qdisc fq || true
        if apply_host_sysctl net.ipv4.tcp_congestion_control bbr; then
            prepare_container_sysctl net.ipv4.tcp_congestion_control bbr
            if (( module_loaded )); then
                printf '%s\n' tcp_bbr > "$work/modules.conf"
                install -D -m 0644 "$work/modules.conf" /etc/modules-load.d/one-components-shared-vps.conf ||
                    info '[BBR] 无法保存模块自动加载配置'
            fi
        fi
    else
        info '[BBR] 加载探测后仍不可用，保留原拥塞算法'
    fi

    mem_kib=$(awk '$1 == "MemTotal:" {print $2; exit}' /proc/meminfo) || mem_kib=0
    local buffer_max=8388608
    if [[ $mem_kib =~ ^[0-9]+$ ]] && (( mem_kib >= 1048576 )); then
        buffer_max=33554432
    elif [[ $mem_kib =~ ^[0-9]+$ ]] && (( mem_kib >= 524288 )); then
        buffer_max=16777216
    fi
    tune_buffers net.core.rmem_max
    tune_buffers net.core.wmem_max
    tune_buffers net.ipv4.tcp_rmem
    tune_buffers net.ipv4.tcp_wmem
    apply_host_sysctl net.ipv4.tcp_mtu_probing 1 || true
    prepare_container_sysctl net.ipv4.tcp_mtu_probing 1
    apply_host_sysctl net.ipv4.tcp_slow_start_after_idle 0 || true
    prepare_container_sysctl net.ipv4.tcp_slow_start_after_idle 0
    if (( ${#host_sysctls[@]} )); then
        printf '%s\n' "${host_sysctls[@]}" > "$work/sysctl.conf"
        install -D -m 0644 "$work/sysctl.conf" /etc/sysctl.d/99-one-components-shared-vps.conf ||
            info '[网络] 无法保存宿主机参数到 /etc/sysctl.d'
    fi
}

if (( network_tuning )); then
    configure_network
fi

export SHARED_IMAGE=$image DIRECT_DOMAIN=$direct CF_DOMAIN=$cf LIBRARY_ORIGIN=$origin
compose() { docker compose -p one-components-shared-vps -f - "$@"; }
{
cat <<'YAML'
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
YAML
if (( ${#container_sysctls[@]} )); then
    printf '    sysctls:\n'
    for key in "${!container_sysctls[@]}"; do
        printf '      %s: "%s"\n' "$key" "${container_sysctls[$key]}"
    done
fi
cat <<'YAML'
volumes:
  caddy-data:
  caddy-config:
YAML
} > "$work/compose.yaml"
compose up -d --no-build --pull never < "$work/compose.yaml"
container=$(compose ps -q shared-vps < "$work/compose.yaml")
[[ -n $container ]] || fail '共享容器启动后未保持运行，请查看容器日志。'
for key in "${!container_sysctls[@]}"; do
    actual=$(docker exec "$container" cat "/proc/sys/${key//./\/}" 2>/dev/null | awk '{$1=$1;print}') || actual=
    if [[ $actual == "${container_sysctls[$key]}" ]]; then
        info "[网络] 容器 $key = $actual"
    else
        info "[网络] 容器 $key 实际为 ${actual:-不可读}，期望 ${container_sysctls[$key]}"
    fi
done
printf '\n%s\n' '后台节点页按栏目填写以下地址'
printf 'Missav 线路：%s  %s\n' "https://$direct/miss" "https://$cf/miss"
printf 'Missav 核心节点：%s\n' "https://$direct/miss"
printf '7mmtv 解析节点：%s  %s\n' "https://$direct/7m/" "https://$cf/7m/"
printf 'Supjav 解析节点：%s  %s\n' "https://$direct/su/" "https://$cf/su/"
printf '17C 本地库：%s  %s\n' "https://$direct/17c" "https://$cf/17c"
