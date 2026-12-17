// Everything the app needs in Azure, in one resource group of its own.
//
//   Container Apps (Express)  runs the app, and costs nothing while nobody uses it
//   Container Registry        holds the app's image, privately
//   Storage                   keeps a copy of the database, so approvals survive a restart
//   Managed identity          how the app signs in to the other two, so there are no passwords to store
//
// deploy.sh runs this twice: first without an image, to create the registry, then with it, to start the app.

param location string = resourceGroup().location

@description('The image to run, for example myregistry.azurecr.io/planner:1. Leave empty to skip the app.')
param image string = ''

@secure()
@description('Optional. Without it the built-in rules make the decisions.')
param anthropicApiKey string = ''

var suffix = uniqueString(resourceGroup().id)
var blobDataContributor = 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
var acrPull = '7f951dda-4ed3-4680-a7ca-43fe172d538d'

resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'inventory-planner'
  location: location
}

resource registry 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: 'planner${suffix}'
  location: location
  sku: { name: 'Basic' }
  properties: { adminUserEnabled: false }
}

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: 'planner${suffix}'
  location: location
  sku: { name: 'Standard_LRS' }
  kind: 'StorageV2'
  properties: {
    allowBlobPublicAccess: false
    allowSharedKeyAccess: false
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
  }

  resource blobs 'blobServices' = {
    name: 'default'

    resource container 'containers' = {
      name: 'planner'
    }
  }
}

resource mayStoreData 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(storage.id, identity.id, blobDataContributor)
  scope: storage
  properties: {
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', blobDataContributor)
  }
}

resource mayPullImage 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(registry.id, identity.id, acrPull)
  scope: registry
  properties: {
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', acrPull)
  }
}

// Made by deploy.sh, which explains why.
resource environment 'Microsoft.App/managedEnvironments@2026-07-01' existing = {
  name: 'inventory-planner'
}

resource app 'Microsoft.App/containerApps@2026-07-01' = if (!empty(image)) {
  name: 'inventory-planner'
  location: location
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identity.id}': {} }
  }
  properties: {
    environmentId: environment.id
    configuration: {
      ingress: {
        external: true
        targetPort: 8000
      }
      registries: [{ server: registry.properties.loginServer, identity: identity.id }]
      secrets: empty(anthropicApiKey) ? [] : [{ name: 'anthropic-api-key', value: anthropicApiKey }]
    }
    template: {
      containers: [
        {
          name: 'planner'
          image: image
          resources: { cpu: json('0.5'), memory: '1Gi' }
          env: concat(
            [
              { name: 'STORAGE_ACCOUNT_URL', value: storage.properties.primaryEndpoints.blob }
              { name: 'AZURE_CLIENT_ID', value: identity.properties.clientId }
            ],
            empty(anthropicApiKey) ? [] : [{ name: 'ANTHROPIC_API_KEY', secretRef: 'anthropic-api-key' }]
          )
        }
      ]
      // One copy at most: the database lives inside the app.
      scale: { minReplicas: 0, maxReplicas: 1 }
    }
  }
  dependsOn: [mayPullImage, mayStoreData]
}

output registry string = registry.name
output loginServer string = registry.properties.loginServer
output url string = empty(image) ? '' : 'https://${app!.properties.configuration.ingress.fqdn}'
