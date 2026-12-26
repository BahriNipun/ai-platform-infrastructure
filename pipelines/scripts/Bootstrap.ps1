param(
    [Parameter(Mandatory)]
    [ValidateSet('init', 'plan', 'apply', 'destroy', 'verify')]
    [string]$Operation,
    [switch]$RequireExisting
)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
# Each Azure CLI task runs one operation. The entry point is at the end of this file.
function Get-BootstrapConfiguration {
    $expression = 'jsonencode(yamldecode(yamldecode(file("dev/variables.yml")).variables.infrastructure))'
    # Terraform console prints the JSON payload as a quoted string.
    $payload = $expression | terraform -chdir=environments console -no-color | ConvertFrom-Json
    return ($payload | ConvertFrom-Json)
}

function Set-TerraformIdentity {
    if ($login.id -ne $config.azure.subscription_id -or $login.tenantId -ne $config.azure.tenant_id -or
        $login.state -ne 'Enabled') {
        throw 'Unexpected Azure subscription or tenant'
    }

    $env:ARM_CLIENT_ID = $env:servicePrincipalId
    $env:ARM_TENANT_ID = $login.tenantId
    $env:ARM_SUBSCRIPTION_ID = $login.id
    $env:ARM_OIDC_AZURE_SERVICE_CONNECTION_ID = $env:AZURESUBSCRIPTION_SERVICE_CONNECTION_ID
    $env:ARM_ADO_PIPELINE_SERVICE_CONNECTION_ID = $env:AZURESUBSCRIPTION_SERVICE_CONNECTION_ID
}

function Get-BootstrapBlobStatus {
    az storage blob exists @auth --container-name $state.bootstrap_container --name $state.bootstrap_key --query exists -o tsv
}

function Initialize-Bootstrap {
    $present = az group exists -n $group -o tsv
    if ($present -eq 'true') {
        $location = az group show -n $group --query location -o tsv
        if ($location -ne $config.region) {
            throw "Unexpected backend group region. Expected $($config.region), found $location."
        }
        az storage account show -g $group -n $account -o none
        if ((Get-BootstrapBlobStatus) -ne 'true') {
            throw 'Missing bootstrap state. See docs/setup.md.'
        }
        ./pipelines/scripts/Write-BackendConfig.ps1 -Target bootstrap
    } else {
        # The first apply uses local state until it creates the storage account.
        if ($present -ne 'false' -or $RequireExisting) {
            throw 'Backend group unavailable'
        }
        $available = az storage account check-name -n $account --query nameAvailable -o tsv
        if ($available -ne 'true') {
            throw 'Storage account name unavailable'
        }
    }
    terraform $root init -lockfile=readonly
}

function Assert-BackendUnchanged {
    $present = az group exists -n $group -o tsv
    if ($present -ne $remote.ToString()) {
        throw 'Backend presence changed after init'
    }
    if ($remote -and (Get-BootstrapBlobStatus) -ne 'true') {
        throw 'Missing bootstrap state'
    }
}

function Assert-SafeBootstrapPlan {
    $data = terraform $root show -json $plan | ConvertFrom-Json -AsHashtable
    if (!$data.complete -or $data.errored) {
        throw 'Incomplete bootstrap plan'
    }

    # Existing backends may only add the session container.
    foreach ($item in $data.resource_changes) {
        $action = $item.change.actions -join ','
        if ($action -eq 'no-op') { continue }

        $allowedResource = !$remote -or $item.address -eq 'azurerm_storage_container.sessions'
        if ($action -ne 'create' -or !$allowedResource) {
            throw "Unexpected backend change to $($item.address)"
        }
    }
}

function Move-BootstrapState {
    if ((Get-BootstrapBlobStatus) -ne 'false') {
        throw 'Refusing to overwrite bootstrap state'
    }
    ./pipelines/scripts/Write-BackendConfig.ps1 -Target bootstrap
    terraform $root init -lockfile=readonly -migrate-state -force-copy
}

function Invoke-BootstrapChange {
    Assert-BackendUnchanged
    $temp = Join-Path $env:AGENT_TEMPDIRECTORY ([guid]::NewGuid().ToString())
    New-Item -ItemType Directory -Path $temp | Out-Null
    if ($IsLinux) { chmod 700 -- $temp }
    $plan = Join-Path $temp 'backend.tfplan'

    try {
        if ($Operation -eq 'destroy') {
            if (!$remote) { throw 'Backend group unavailable' }
            . "$PSScriptRoot/Destroy-Bootstrap.ps1"
            return
        }

        terraform $root plan -lock-timeout=2m "-out=$plan"
        Assert-SafeBootstrapPlan
        terraform $root apply -lock-timeout=2m $plan
        if (!$remote) { Move-BootstrapState }
    } finally {
        Remove-Item -LiteralPath $temp -Recurse -Force
    }
}

function Confirm-Bootstrap {
    if ((Get-BootstrapBlobStatus) -ne 'true') {
        throw 'Remote bootstrap state missing'
    }
    terraform $root plan -lock-timeout=2m -detailed-exitcode
    if ($LASTEXITCODE -eq 2) {
        throw 'Bootstrap configuration still has pending changes'
    }
}

# Authenticate each operation against the subscription in the shared configuration.
$config = Get-BootstrapConfiguration
$login = az account show -o json | ConvertFrom-Json
Set-TerraformIdentity

$state = $config.state
$group = $state.resource_group
$account = $state.account
$auth = @('--account-name', $account, '--auth-mode', 'login')
$root = '-chdir=terraform/bootstrap'
$remote = Test-Path -LiteralPath 'terraform/bootstrap/backend.generated.tf'

switch ($Operation) {
    'init'    { Initialize-Bootstrap }
    'plan'    {
        Assert-BackendUnchanged
        terraform $root plan -lock-timeout=2m
    }
    'apply'   { Invoke-BootstrapChange }
    'destroy' { Invoke-BootstrapChange }
    'verify'  { Confirm-Bootstrap }
}
