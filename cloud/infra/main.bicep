// Azure resources for the pk-price-pipeline lakehouse (resource-group scope).
//
//   ADLS Gen2 storage   containers: raw (original Excel/PDF files), lake (bronze/silver/gold Delta)
//   Databricks          Premium workspace; Spark jobs read/write the lake
//   Managed identity    lets the GitHub Actions workflow upload raw files via OIDC (no secrets)
//
// Cost notes (Azure for Students):
//   - enableNoPublicIp = false avoids the NAT gateway Azure otherwise creates for the
//     Databricks-managed VNet (~USD 1/day even when idle).
//   - Storage is a few MB (cents per month). Compute only exists while a job runs.

@description('Azure region for all resources.')
param location string = resourceGroup().location

@description('Short prefix used in resource names.')
@maxLength(10)
param prefix string = 'pkprices'

@description('GitHub repository allowed to upload raw files, as owner/name.')
param githubRepo string = 'tayyabrasheed1/pk-price-pipeline'

@description('Branch whose workflows may log in to Azure.')
param githubBranch string = 'main'

@description('Object id of the person deploying (for uploading the initial raw files). Leave empty to skip.')
param uploaderPrincipalId string = ''

var suffix = substring(uniqueString(resourceGroup().id), 0, 6)
var storageName = toLower('${prefix}${suffix}')
var blobDataContributor = 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: storageName
  location: location
  sku: { name: 'Standard_LRS' }
  kind: 'StorageV2'
  properties: {
    isHnsEnabled: true // ADLS Gen2
    minimumTlsVersion: 'TLS1_2'
    allowBlobPublicAccess: false
    supportsHttpsTrafficOnly: true
    accessTier: 'Hot'
  }
}

resource blobService 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' = {
  parent: storage
  name: 'default'
}

resource rawContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobService
  name: 'raw'
}

resource lakeContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobService
  name: 'lake'
}

// ---------------------------------------------------------------- GitHub Actions -> Azure (OIDC)
resource githubIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-${prefix}-github'
  location: location
}

resource githubFederation 'Microsoft.ManagedIdentity/userAssignedIdentities/federatedIdentityCredentials@2023-01-31' = {
  parent: githubIdentity
  name: 'github-${githubBranch}'
  properties: {
    issuer: 'https://token.actions.githubusercontent.com'
    subject: 'repo:${githubRepo}:ref:refs/heads/${githubBranch}'
    audiences: [ 'api://AzureADTokenExchange' ]
  }
}

resource githubCanWriteBlobs 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(storage.id, githubIdentity.id, blobDataContributor)
  scope: storage
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', blobDataContributor)
    principalId: githubIdentity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

resource uploaderCanWriteBlobs 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(uploaderPrincipalId)) {
  name: guid(storage.id, uploaderPrincipalId, blobDataContributor)
  scope: storage
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', blobDataContributor)
    principalId: uploaderPrincipalId
    principalType: 'User'
  }
}

// ---------------------------------------------------------------- Databricks
resource databricks 'Microsoft.Databricks/workspaces@2024-05-01' = {
  name: 'dbw-${prefix}'
  location: location
  sku: { name: 'premium' }
  properties: {
    managedResourceGroupId: subscriptionResourceId('Microsoft.Resources/resourceGroups', 'rg-${prefix}-dbx-managed')
    parameters: {
      enableNoPublicIp: { value: false }
    }
  }
}

output storageAccount string = storage.name
output databricksHost string = 'https://${databricks.properties.workspaceUrl}'
output githubClientId string = githubIdentity.properties.clientId
output tenantId string = tenant().tenantId
output subscriptionId string = subscription().subscriptionId
