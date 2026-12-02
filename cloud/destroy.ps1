<#
.SYNOPSIS
  Delete everything deploy.ps1 created (stops all Azure costs) and remove the repo variables.
  The Databricks-managed resource group is deleted automatically with the workspace.
#>
param(
    [string]$ResourceGroup = "rg-pkprices",
    [string]$Repo = "tayyabrasheed1/pk-price-pipeline"
)
$ErrorActionPreference = "Continue"
az group delete -n $ResourceGroup --yes
foreach ($v in "AZURE_CLIENT_ID", "AZURE_TENANT_ID", "AZURE_SUBSCRIPTION_ID", "AZURE_STORAGE_ACCOUNT") {
    gh variable delete $v --repo $Repo
}
Write-Host "Deleted $ResourceGroup and the GitHub variables."
