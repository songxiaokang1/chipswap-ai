#Requires -Version 5.1
<#
  芯替智审 (ChipSwap AI) 华为云华北-北京四 (cn-north-4a) 最小按需规格一键开通脚本
  严格遵循预算门禁：
    - 复用现网 VPC + 子网 + SSH 密钥对（通过环境变量注入，不硬编码账号资源 ID）
    - 新建安全组 chipswap-sg (¥0)
    - RDS MySQL 8.0 单机最小配 rds.mysql.large.arm2.single + 40GB CLOUDSSD (~¥0.50/时)
    - DCS Redis 6.0 单机最小配 redis.single.xu1.tiny.128 128MB (~¥0.06/时)
    - ECS s6.large.2 (2v4G Ubuntu 22.04 + 40GB GPSSD) + 5M 按流量 EIP (~¥0.40/时)
  状态与凭据仅保存在 $env:TEMP\chipswap-cloud-state.json（不进入 Git 仓库）。
  使用前请设置环境变量：
    $env:HWCLOUD_PROJECT_ID, $env:HWCLOUD_VPC_ID, $env:HWCLOUD_SUBNET_ID,
    $env:HWCLOUD_KEY_NAME, $env:HWCLOUD_UBUNTU_IMG (可选: HWCLOUD_VPC_CIDR)
#>

$ErrorActionPreference = "Stop"
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)

$REGION      = if ($env:HWCLOUD_REGION) { $env:HWCLOUD_REGION } else { "cn-north-4" }
$AZ          = if ($env:HWCLOUD_AZ) { $env:HWCLOUD_AZ } else { "cn-north-4a" }
$PROJECT_ID  = $env:HWCLOUD_PROJECT_ID
$VPC_ID      = $env:HWCLOUD_VPC_ID
$SUBNET_ID   = $env:HWCLOUD_SUBNET_ID
$VPC_CIDR    = if ($env:HWCLOUD_VPC_CIDR) { $env:HWCLOUD_VPC_CIDR } else { "10.0.0.0/16" }
$KEY_NAME    = $env:HWCLOUD_KEY_NAME
$UBUNTU_IMG  = $env:HWCLOUD_UBUNTU_IMG

foreach ($req in @("HWCLOUD_PROJECT_ID", "HWCLOUD_VPC_ID", "HWCLOUD_SUBNET_ID", "HWCLOUD_KEY_NAME", "HWCLOUD_UBUNTU_IMG")) {
    if (-not [Environment]::GetEnvironmentVariable($req)) {
        throw "缺少必需环境变量: $req，请先配置后再执行。"
    }
}

$STATE_FILE  = Join-Path $env:TEMP "chipswap-cloud-state.json"
$TMP_DIR     = Join-Path $env:TEMP "chipswap-cloud-json"
New-Item -ItemType Directory -Force -Path $TMP_DIR | Out-Null

function Write-JsonNoBom([string]$Path, $Obj) {
    $json = $Obj | ConvertTo-Json -Depth 12
    [System.IO.File]::WriteAllText($Path, $json, $Utf8NoBom)
}

function New-StrongPassword {
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    $bytes = New-Object byte[] 12
    $rng.GetBytes($bytes)
    $hex = ($bytes | ForEach-Object { $_.ToString("x2") }) -join ""
    return "Cs!" + $hex.Substring(0, 12) + "9A"
}

function Invoke-HcloudJson([string[]]$ArgsList) {
    Write-Host ">> hcloud $($ArgsList -join ' ')" -ForegroundColor Cyan
    $out = & hcloud @ArgsList 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) {
        throw "hcloud 执行失败 (exit=$LASTEXITCODE): $out"
    }
    $startIdx = $out.IndexOf("{")
    if ($startIdx -lt 0) {
        throw "hcloud 未返回 JSON，原始输出: $out"
    }
    $jsonText = $out.Substring($startIdx)
    try {
        return ($jsonText | ConvertFrom-Json)
    } catch {
        throw "解析 hcloud JSON 失败，原始输出: $out"
    }
}

$state = [ordered]@{
    deployment_id = "chipswap-ict-$(Get-Date -Format 'yyyyMMddHHmmss')"
    region        = $REGION
    az            = $AZ
    vpc_id        = $VPC_ID
    subnet_id     = $SUBNET_ID
    sg_id         = ""
    rds_id        = ""
    rds_ip        = ""
    rds_password  = New-StrongPassword
    dcs_id        = ""
    dcs_ip        = ""
    dcs_password  = New-StrongPassword
    ecs_id        = ""
    ecs_eip       = ""
    ecs_private_ip = ""
    created_at    = (Get-Date).ToString("o")
}
Write-JsonNoBom $STATE_FILE $state

Write-Host "`n[1/4] 检查或创建安全组 chipswap-sg 与入站规则..." -ForegroundColor Green
$sgList = Invoke-HcloudJson @("VPC", "ListSecurityGroups", "--cli-region=$REGION")
$existingSg = $sgList.security_groups | Where-Object { $_.name -eq "chipswap-sg" } | Select-Object -First 1
if ($existingSg) {
    $state.sg_id = $existingSg.id
    Write-Host "  复用已存在安全组 chipswap-sg: $($state.sg_id)"
} else {
    $sgRes = Invoke-HcloudJson @(
        "VPC", "CreateSecurityGroup",
        "--cli-region=$REGION",
        "--security_group.name=chipswap-sg",
        "--security_group.description=ChipSwap AI ICT Demo SG"
    )
    $state.sg_id = $sgRes.security_group.id
    Write-Host "  新建安全组 chipswap-sg: $($state.sg_id)"
}
Write-JsonNoBom $STATE_FILE $state

$rules = @(
    @{ port = "22";   cidr = "0.0.0.0/0";    desc = "SSH deploy" },
    @{ port = "8000"; cidr = "0.0.0.0/0";    desc = "ChipSwap Web Demo" },
    @{ port = "3306"; cidr = $VPC_CIDR; desc = "RDS MySQL VPC internal" },
    @{ port = "6379"; cidr = $VPC_CIDR; desc = "DCS Redis VPC internal" }
)
foreach ($r in $rules) {
    try {
        Invoke-HcloudJson @(
            "VPC", "CreateSecurityGroupRule",
            "--cli-region=$REGION",
            "--security_group_rule.security_group_id=$($state.sg_id)",
            "--security_group_rule.direction=ingress",
            "--security_group_rule.ethertype=IPv4",
            "--security_group_rule.protocol=tcp",
            "--security_group_rule.multiport=$($r.port)",
            "--security_group_rule.remote_ip_prefix=$($r.cidr)",
            "--security_group_rule.description=$($r.desc)"
        ) | Out-Null
    } catch {
        Write-Host "  规则 $($r.port) 跳过或已存在: $($_.Exception.Message.Split([Environment]::NewLine)[0])" -ForegroundColor DarkYellow
    }
}

Write-Host "`n[2/4] 创建 RDS MySQL 8.0 单机最小配 (rds.mysql.large.arm2.single, 40GB, postPaid)..." -ForegroundColor Green
$rdsJson = Join-Path $TMP_DIR "rds-create.json"
Write-JsonNoBom $rdsJson @{
    path = @{ project_id = $PROJECT_ID }
    body = @{
        name              = "chipswap-rds"
        region            = $REGION
        datastore         = @{ type = "MySQL"; version = "8.0" }
        flavor_ref        = "rds.mysql.large.arm2.single"
        volume            = @{ type = "CLOUDSSD"; size = 40 }
        vpc_id            = $VPC_ID
        subnet_id         = $SUBNET_ID
        security_group_id = $state.sg_id
        availability_zone = $AZ
        password          = $state.rds_password
        port              = "3306"
        charge_info       = @{ charge_mode = "postPaid" }
    }
}
$rdsRes = Invoke-HcloudJson @("RDS", "CreateInstance", "--cli-region=$REGION", "--cli-jsonInput=$rdsJson")
$state.rds_id = $rdsRes.instance.id
Write-JsonNoBom $STATE_FILE $state
Write-Host "  RDS ID: $($state.rds_id) (后台初始化中，通常需 4~7 分钟)"

Write-Host "`n[3/4] 创建 DCS Redis 6.0 单机最小配 (redis.single.xu1.tiny.128, 128MB, 按需)..." -ForegroundColor Green
$dcsJson = Join-Path $TMP_DIR "dcs-create.json"
Write-JsonNoBom $dcsJson @{
    path = @{ project_id = $PROJECT_ID }
    body = @{
        name              = "chipswap-redis"
        engine            = "Redis"
        engine_version    = "6.0"
        capacity          = 0.125
        spec_code         = "redis.single.xu1.tiny.128"
        az_codes          = @($AZ)
        vpc_id            = $VPC_ID
        subnet_id         = $SUBNET_ID
        password          = $state.dcs_password
        port              = 6379
        instance_num      = 1
        no_password_access = $false
    }
}
$dcsRes = Invoke-HcloudJson @("DCS", "CreateInstance", "--cli-region=$REGION", "--cli-jsonInput=$dcsJson")
$state.dcs_id = $dcsRes.instances[0].instance_id
Write-JsonNoBom $STATE_FILE $state
Write-Host "  DCS ID: $($state.dcs_id) (后台初始化中，通常需 1~3 分钟)"

Write-Host "`n[4/4] 创建 ECS s6.large.2 (2v4G Ubuntu 22.04 + 40GB GPSSD + 5M 按流量 EIP)..." -ForegroundColor Green
$ecsJson = Join-Path $TMP_DIR "ecs-create.json"
Write-JsonNoBom $ecsJson @{
    path = @{ project_id = $PROJECT_ID }
    body = @{
        server = @{
            name              = "chipswap-ecs"
            flavorRef         = "s6.large.2"
            imageRef          = $UBUNTU_IMG
            vpcid             = $VPC_ID
            availability_zone = $AZ
            key_name          = $KEY_NAME
            nics              = @(@{ subnet_id = $SUBNET_ID })
            security_groups   = @(@{ id = $state.sg_id })
            root_volume       = @{ volumetype = "GPSSD"; size = 40 }
            publicip          = @{
                eip = @{
                    iptype    = "5_bgp"
                    bandwidth = @{
                        size       = 5
                        sharetype  = "PER"
                        chargemode = "traffic"
                    }
                }
            }
            count             = 1
        }
    }
}
$ecsRes = Invoke-HcloudJson @("ECS", "CreateServers", "--cli-region=$REGION", "--cli-jsonInput=$ecsJson")
if ($ecsRes.serverIds -and $ecsRes.serverIds.Count -gt 0) {
    $state.ecs_id = $ecsRes.serverIds[0]
}
Write-JsonNoBom $STATE_FILE $state
Write-Host "  ECS 创建任务已提交 (ID=$($state.ecs_id))，状态文件已写入: $STATE_FILE"

Write-Host "`n全部 4 组资源下单完成！请回到聊天框回复“资源已下单”，我将自动轮询就绪状态、获取内网/公网 IP 并一键部署 ChipSwap AI。" -ForegroundColor Yellow
