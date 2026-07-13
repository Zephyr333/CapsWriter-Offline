[CmdletBinding()]
param([switch]$NoPause)

#Requires -RunAsAdministrator
$ErrorActionPreference = 'Stop'
$newName = 'CapsWriter Offline Server (TCP 6017-6099)'
$oldNames = @('CapsWriter Offline Server (TCP 6017)', 'CapsWriterOffline-Server-TCP-6017')
$names = $oldNames + $newName

try {
    $rules = @(Get-NetFirewallRule -ErrorAction SilentlyContinue | Where-Object DisplayName -in $names)
    if (-not $rules) {
        $rule = New-NetFirewallRule `
            -DisplayName $newName `
            -Description 'CapsWriter 本地启动器的自动端口范围，仅允许本地子网访问。' `
            -Direction Inbound `
            -Action Allow `
            -Enabled True `
            -Profile Any `
            -Protocol TCP `
            -LocalPort '6017-6099' `
            -RemoteAddress LocalSubnet
        $rules = @($rule)
    }

    foreach ($rule in $rules) {
        Set-NetFirewallRule -Name $rule.Name -Enabled True -Profile Any -Direction Inbound -Action Allow | Out-Null
        $rule | Get-NetFirewallPortFilter |
            Set-NetFirewallPortFilter -Protocol TCP -LocalPort '6017-6099' -RemotePort Any | Out-Null
        $rule | Get-NetFirewallAddressFilter |
            Set-NetFirewallAddressFilter -RemoteAddress LocalSubnet | Out-Null
        if ($rule.DisplayName -ne $newName) {
            Set-NetFirewallRule -Name $rule.Name -NewDisplayName $newName | Out-Null
        }
    }

    Write-Host 'CapsWriter 防火墙权限已恢复：TCP 6017-6099，远端仅限 LocalSubnet。' -ForegroundColor Green
} catch {
    Write-Host $_ -ForegroundColor Red
    throw
} finally {
    if (-not $NoPause) { [void](Read-Host '按 Enter 关闭') }
}
