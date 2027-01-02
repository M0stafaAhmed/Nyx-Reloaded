# Test the storage helper with in-scope stand-ins only. Never service a real volume.
$ErrorActionPreference = 'Stop'
$path = Join-Path $PSScriptRoot 'copy-storage.ps1'
$example = Join-Path $PSScriptRoot 'fixture [1].bin'
$fixtureVolume = [pscustomobject]@{ DriveType = 'Fixed'; HealthStatus = 'Healthy' }
$ops = [Collections.Generic.List[string]]::new()
function Get-Volume($FilePath) {
    if ($FilePath -ne $example) { throw 'Wrong file' }
    if ($case -eq 'unavailable') { throw 'Access denied' }
    if ($case -eq 'ambiguous') { return $fixtureVolume, $fixtureVolume }
    return $fixtureVolume
}
function Get-Partition($Volume) {
    if (![object]::ReferenceEquals($Volume, $fixtureVolume)) { throw 'Wrong volume' }
    return [pscustomobject]@{DiskNumber = 0}
}
function Get-Disk($Number) {
    if ($null -eq $Number -or $Number -ne 0) { throw 'Wrong disk' }
    $bus = if ($case -eq 'nvme') { 'NVMe' } else { 'SATA' }
    return [pscustomobject]@{BusType = $bus; UniqueId = 'disk-test'; IsReadOnly = ($case -eq 'readonly')}
}
function Get-PhysicalDisk($UniqueId) {
    if ($UniqueId -ne 'disk-test' -or $case -eq 'nvme') { throw 'Wrong physical disk' }
    $type = if ($case -eq 'hdd') { 'HDD' } else { 'SSD' }
    return [pscustomobject]@{MediaType = $type; UniqueId = $UniqueId}
}
function Write-VolumeCache {
    [CmdletBinding()]param($InputObject)
    if (![object]::ReferenceEquals($InputObject, $fixtureVolume)) { throw 'Wrong flush target' }
    $ops.Add('flush')
    if ($case -eq 'flush-error') { Write-Error 'Flush denied' }
}
function Optimize-Volume {
    [CmdletBinding()]param($InputObject, [switch]$ReTrim)
    if (!$ReTrim -or ![object]::ReferenceEquals($InputObject, $fixtureVolume)) { throw 'Wrong trim target' }
    $ops.Add('trim')
    if ($case -eq 'trim-error') { throw 'ReTrim denied' }
}
foreach ($case in 'ssd','nvme','flush-error','trim-error','hdd','ambiguous','unavailable','readonly') {
    $ops.Clear()
    $report = & $path -DestinationFile $example | ConvertFrom-Json
    if ($case -in 'hdd','ambiguous','unavailable','readonly') {
        if ($ops.Count -or $report.flush -ne 'skipped' -or $report.retrim -ne 'skipped' -or !$report.reason) {
            throw "Unsafe SSD selection for $case"
        }
    } else {
        if (($ops -join ',') -ne 'flush,trim' -or
            (($report.flush -eq 'ok') -ne ($case -ne 'flush-error')) -or
            (($report.retrim -eq 'ok') -ne ($case -ne 'trim-error'))) {
            throw "Unexpected storage result for $case ($report)"
        }
    }
    Write-Host "PASS $case"
}
