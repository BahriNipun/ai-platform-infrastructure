#requires -Version 7.3
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$env:CHECKPOINT_DISABLE = '1'
Push-Location (Join-Path $PSScriptRoot '..')
try {
    terraform version
    ./pipelines/scripts/Write-BackendConfig.ps1 -Target bootstrap -CheckOnly
    ./pipelines/scripts/Write-BackendConfig.ps1 -Target dev -CheckOnly
    terraform fmt -check -diff -recursive terraform
    foreach ($root in 'bootstrap', 'modules/aks', 'platform') {
        $path = "-chdir=terraform/$root"
        terraform $path init -backend=false -input=false -lockfile=readonly
        terraform $path validate
    }
} finally {
    Pop-Location
}
