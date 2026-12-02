<#
.SYNOPSIS
  Deploy the pk-price-pipeline lakehouse to Azure (storage + Databricks + GitHub OIDC),
  upload the raw files and deploy the Databricks job.

.PREREQUISITES
  az login                          (Azure CLI)
  Databricks CLI  (winget install Databricks.DatabricksCLI)
  gh auth login                     (GitHub CLI, to set the repo variables)
  The Python venv of this repo      (.venv, with: pip install -e ".[dev,azure]")

.EXAMPLE
  ./cloud/deploy.ps1 -Location eastus
#>
param(
    [string]$Location = "eastus",
    [string]$ResourceGroup = "rg-pkprices",
    [string]$Repo = "tayyabrasheed1/pk-price-pipeline"
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$py = Join-Path $root ".venv\Scripts\python.exe"

function Step($msg) { Write-Host "`n=== $msg ===" -ForegroundColor Cyan }
function Check() { if ($LASTEXITCODE -ne 0) { throw "command failed (exit $LASTEXITCODE)" } }

Step "Azure account"
az account show --query "{subscription:name, user:user.name}" -o table; Check

Step "Resource group $ResourceGroup in $Location"
az group create -n $ResourceGroup -l $Location -o none; Check

Step "Infrastructure (Bicep): storage, Databricks workspace, GitHub identity"
$me = az ad signed-in-user show --query id -o tsv; Check
$out = az deployment group create -g $ResourceGroup -f cloud/infra/main.bicep `
    -p githubRepo=$Repo uploaderPrincipalId=$me `
    --query properties.outputs -o json | ConvertFrom-Json; Check
$storage = $out.storageAccount.value
$env:DATABRICKS_HOST = $out.databricksHost.value
$env:DATABRICKS_AUTH_TYPE = "azure-cli"
Write-Host "storage:    $storage"
Write-Host "databricks: $($env:DATABRICKS_HOST)"

Step "Databricks secret scope with the storage key"
$key = az storage account keys list -g $ResourceGroup -n $storage --query "[0].value" -o tsv; Check
databricks secrets create-scope pkprices 2>$null   # ignore 'already exists'
databricks secrets put-secret pkprices storage-key --string-value $key; Check

Step "Upload raw files (role assignment can take a minute to apply)"
& $py -m pip install -q -e ".[azure]"; Check
for ($i = 1; $i -le 6; $i++) {
    & $py -m pkprices.azure_upload --account $storage
    if ($LASTEXITCODE -eq 0) { break }
    Write-Host "waiting for permissions to propagate ($i/6)..."; Start-Sleep -Seconds 30
}
Check

Step "Deploy the Databricks bundle (wheel + weekly job)"
databricks bundle deploy --var="storage_account=$storage"; Check

Step "GitHub repo variables for the weekly upload (OIDC, no secrets)"
gh variable set AZURE_CLIENT_ID --repo $Repo --body $out.githubClientId.value; Check
gh variable set AZURE_TENANT_ID --repo $Repo --body $out.tenantId.value; Check
gh variable set AZURE_SUBSCRIPTION_ID --repo $Repo --body $out.subscriptionId.value; Check
gh variable set AZURE_STORAGE_ACCOUNT --repo $Repo --body $storage; Check

Write-Host "`nDone. Run the job once now with:" -ForegroundColor Green
Write-Host "  `$env:DATABRICKS_HOST='$($env:DATABRICKS_HOST)'; `$env:DATABRICKS_AUTH_TYPE='azure-cli'"
Write-Host "  databricks bundle run lakehouse --var=`"storage_account=$storage`""
