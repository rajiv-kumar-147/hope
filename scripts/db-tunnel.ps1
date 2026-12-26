param(
    [string]$KeyPath = "C:\Users\rk170\Downloads\ssh-key-2026-11-03.key",
    [string]$SshHost = "152.67.7.116",
    [string]$SshUser = "ubuntu",
    [string]$Service = "unsecuredapikeys-db",
    [int]$LocalPort = 5433,
    [string]$FallbackIp = "172.17.0.2",
    [int]$DbPort = 5432,
    [int]$RetrySeconds = 5
)

function Get-DbIp {
    try {
        $out = & ssh -i $KeyPath -o BatchMode=yes -o ConnectTimeout=15 `
            "$SshUser@$SshHost" "sudo dokku postgres:info $Service" 2>$null
        $m = [regex]::Match(($out -join "`n"), 'Internal ip:\s+([0-9.]+)')
        if ($m.Success) { return $m.Groups[1].Value }
    } catch {
    }
    return $FallbackIp
}

while ($true) {
    $dbIp = Get-DbIp
    $stamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    Write-Host "[$stamp] tunnel 127.0.0.1:$LocalPort -> ${dbIp}:${DbPort} via $SshUser@$SshHost"

    & ssh -i $KeyPath -N `
        -o BatchMode=yes `
        -o ExitOnForwardFailure=yes `
        -o ServerAliveInterval=30 `
        -o ServerAliveCountMax=3 `
        -o TCPKeepAlive=yes `
        -L "${LocalPort}:${dbIp}:${DbPort}" "$SshUser@$SshHost"

    $stamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    Write-Host "[$stamp] tunnel exited ($LASTEXITCODE); retry in ${RetrySeconds}s"
    Start-Sleep -Seconds $RetrySeconds
}
