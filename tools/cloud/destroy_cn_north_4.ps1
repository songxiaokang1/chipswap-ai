#Requires -Version 5.1
<#
  芯替智审 (ChipSwap AI) 华为云资源逆序一键全量销毁脚本
  读取 $env:TEMP\chipswap-cloud-state.json，按安全逆序彻底删除：
    ECS (含系统盘与 EIP) -> DCS Redis -> RDS MySQL -> 安全组 chipswap-sg
  并在结束后只读核对 4 项资源列表全部归 0。
#>

$ErrorActionPreference = "Continue"
$STATE_FILE = Join-Path $env:TEMP "chipswap-cloud-state.json"
if (-not (Test-Path $STATE_FILE)) {
    Write-Host "未找到状态文件: $STATE_FILE" -ForegroundColor Red
    exit 1
}

$state = Get-Content $STATE_FILE -Raw -Encoding UTF8 | ConvertFrom-Json
$REGION = $state.region

Write-Host "================ 开始逆序全量销毁 ($($state.deployment_id)) ================" -ForegroundColor Yellow

if ($state.ecs_id) {
    Write-Host "[1/4] 删除 ECS ($($state.ecs_id)) + 绑定 EIP + 系统盘..." -ForegroundColor Cyan
    hcloud ECS DeleteServers --cli-region=$REGION --servers.1.id=$($state.ecs_id) --delete_publicip=true --delete_volume=true
}

if ($state.dcs_id) {
    Write-Host "[2/4] 删除 DCS Redis ($($state.dcs_id))..." -ForegroundColor Cyan
    hcloud DCS BatchDeleteInstances --cli-region=$REGION --instances.1=$($state.dcs_id)
}

if ($state.rds_id) {
    Write-Host "[3/4] 删除 RDS MySQL ($($state.rds_id))..." -ForegroundColor Cyan
    hcloud RDS DeleteInstance --cli-region=$REGION --instance_id=$($state.rds_id)
}

if ($state.sg_id) {
    Write-Host "[4/4] 等待 25 秒待实例解绑后删除安全组 ($($state.sg_id))..." -ForegroundColor Cyan
    Start-Sleep -Seconds 25
    hcloud VPC DeleteSecurityGroup --cli-region=$REGION --security_group_id=$($state.sg_id)
}

Write-Host "`n================ 只读核对剩余资源（期望全部为 0） ================" -ForegroundColor Green
Write-Host "ECS:" ; hcloud ECS ListServersDetails --cli-region=$REGION
Write-Host "EIP:" ; hcloud EIP ListPublicips --cli-region=$REGION
Write-Host "RDS:" ; hcloud RDS ListInstances --cli-region=$REGION
Write-Host "DCS:" ; hcloud DCS ListInstances --cli-region=$REGION
