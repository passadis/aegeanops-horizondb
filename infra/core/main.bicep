// AegeanOps core layer: everything that lives for the whole milestone. The HorizonDB cluster comes and goes per
// session in infra/db (no Stop/Start in Sweden Central). Promoted from spikes/04-agent-db (ADR 0004).
// No keys anywhere: Foundry, App Insights and Log Analytics use Entra only; Container Apps logs go through
// Azure Monitor (diagnostic settings), not a workspace shared key.

targetScope = 'resourceGroup'

param location string = resourceGroup().location
@description('Environment name (azd: AZURE_ENV_NAME). Lowercase letters, digits, hyphens; part of every resource name.')
@minLength(2)
@maxLength(16)
param envName string = 'm4'
@description('Value of the expires tag (yyyy-mm-dd). Default: 30 days from the deployment.')
param expires string = dateTimeAdd(utcNow(), 'P30D', 'yyyy-MM-dd')
@description('Object ID of the person deploying (Foundry Project Manager on the project, AcrPush for azd deploy).')
param deployerObjectId string
param deployerPrincipalType string = 'User'
param chatModelVersion string = '2026-03-05'
@description('gpt-5.4 GlobalStandard capacity in thousands of tokens per minute.')
param chatCapacity int = 50
@description('API image. scripts/core-up.sh passes the running image so a re-run does not reset `azd deploy`/`api-deploy.sh`.')
param apiImage string = 'mcr.microsoft.com/k8se/quickstart:latest'
@description('Client ID of the API app registration (scripts/entra-app.sh). Empty: the API refuses every token.')
param apiClientId string = ''
@description('HorizonDB writer FQDN (scripts/db-up.sh sets it after each recreate).')
param pgHost string = ''
@description('3-character random suffix in the resource names (aegean<xyz>), chosen once per azd environment by the core preprovision hook. Empty: the original aegeanops names (m4 and environments made before the suffix). The API identity and app keep fixed names inside the group: the identity name is the database role the API signs in as.')
@maxLength(3)
param nameSuffix string = ''

var tags = {
  project: 'aegeanops'
  purpose: 'demo'
  expires: expires
}
var stem = empty(nameSuffix) ? 'aegeanops' : 'aegean${nameSuffix}'
var suffix = substring(uniqueString(resourceGroup().id), 0, 6)   // globally unique names (Foundry subdomain, ACR)
var accountName = 'aif-${stem}-${envName}-${suffix}'
var projectName = 'proj-${stem}-${envName}'

// --- identity for the API (mapped to api_writer in the database by the db hook) ---------------------------------
resource apiIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-aegeanops-api'
  location: location
  tags: tags
}

// --- network -------------------------------------------------------------------------------------------------------
resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: 'vnet-${stem}-${envName}'
  location: location
  tags: tags
  properties: {
    addressSpace: { addressPrefixes: [ '172.20.0.0/16' ] }
    subnets: [
      {
        name: 'snet-agents'   // Foundry agent network injection (fixed at account creation)
        properties: {
          addressPrefix: '172.20.0.0/24'
          defaultOutboundAccess: true
          delegations: [ { name: 'Microsoft.App.environments', properties: { serviceName: 'Microsoft.App/environments' } } ]
        }
      }
      {
        name: 'snet-pe'       // HorizonDB private endpoints (infra/db)
        properties: { addressPrefix: '172.20.1.0/27', defaultOutboundAccess: false }
      }
      {
        name: 'snet-aca'      // Container Apps environment (workload profiles: /27 minimum)
        properties: {
          addressPrefix: '172.20.2.0/24'
          defaultOutboundAccess: true
          delegations: [ { name: 'Microsoft.App.environments', properties: { serviceName: 'Microsoft.App/environments' } } ]
        }
      }
    ]
  }
}

resource hdbZone 'Microsoft.Network/privateDnsZones@2024-06-01' = {
  name: 'privatelink.horizondb.azure.com'
  location: 'global'
  tags: tags
}

resource hdbZoneLink 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2024-06-01' = {
  parent: hdbZone
  name: 'link-${vnet.name}'
  location: 'global'
  tags: tags
  properties: {
    registrationEnabled: false
    virtualNetwork: { id: vnet.id }
  }
}

// --- monitoring (Entra-only ingestion) ------------------------------------------------------------------------------
resource logs 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: 'log-${stem}-${envName}'
  location: location
  tags: tags
  properties: {
    sku: { name: 'PerGB2018' }
    retentionInDays: 30
    features: { disableLocalAuth: true }
  }
}

resource appInsights 'Microsoft.Insights/components@2020-02-02' = {
  name: 'appi-${stem}-${envName}'
  location: location
  tags: tags
  kind: 'web'
  properties: {
    Application_Type: 'web'
    WorkspaceResourceId: logs.id
    DisableLocalAuth: true
  }
}

// --- Foundry: account (agent network injection), project, gpt-5.4 for the agents -----------------------------------
#disable-next-line BCP036 BCP037
resource account 'Microsoft.CognitiveServices/accounts@2025-04-01-preview' = {
  name: accountName
  location: location
  tags: tags
  sku: { name: 'S0' }
  kind: 'AIServices'
  identity: { type: 'SystemAssigned' }
  properties: {
    allowProjectManagement: true
    customSubDomainName: accountName
    disableLocalAuth: true
    publicNetworkAccess: 'Enabled'   // Entra only; turning it off is a milestone-5 hardening item (ADR 0004)
    networkAcls: { defaultAction: 'Allow', virtualNetworkRules: [], ipRules: [] }
    networkInjections: [
      {
        scenario: 'agent'
        subnetArmId: '${vnet.id}/subnets/snet-agents'
        useMicrosoftManagedNetwork: false
      }
    ]
  }
}

resource project 'Microsoft.CognitiveServices/accounts/projects@2025-04-01-preview' = {
  parent: account
  name: projectName
  location: location
  tags: tags
  identity: { type: 'SystemAssigned' }
  properties: {
    displayName: projectName
    description: 'AegeanOps fault desk agents'
  }
}

resource chat 'Microsoft.CognitiveServices/accounts/deployments@2025-04-01-preview' = {
  parent: account
  name: 'gpt-5.4'
  sku: { name: 'GlobalStandard', capacity: chatCapacity }
  properties: {
    model: { format: 'OpenAI', name: 'gpt-5.4', version: chatModelVersion }
    versionUpgradeOption: 'NoAutoUpgrade'
  }
  dependsOn: [ project ]
}

var foundryProjectManager = 'eadc314b-1a2d-4efa-be10-5d325db5065e'
var azureAiUser = '53ca6127-db72-4b80-b1b0-d745d6d5456d'
var foundryAgentConsumer = 'eed3b665-ab3a-47b6-8f48-c9382fb1dad6'   // invoke agent endpoints only
var acrPull = '7f951dda-4ed3-4680-a7ca-43fe172d538d'
var acrPush = '8311e382-0749-4cb8-b61a-304f252e45ec'
var speechUser = 'f2dc8367-1007-4938-bd23-fe263f013447'   // Cognitive Services Speech User: call Speech, no management

resource deployerOnProject 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: project
  name: guid(project.id, deployerObjectId, foundryProjectManager)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', foundryProjectManager)
    principalId: deployerObjectId
    principalType: deployerPrincipalType
  }
}

resource projectOnAccount 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: account
  name: guid(account.id, project.id, azureAiUser)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', azureAiUser)
    principalId: project.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

// The API invokes the two hosted agents (triage); it can't create, change or delete them.
resource apiOnProject 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: project
  name: guid(project.id, apiIdentity.id, foundryAgentConsumer)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', foundryAgentConsumer)
    principalId: apiIdentity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

// Voice (milestone 5, ADR 0010): the API transcribes (MAI-Transcribe-2.5) and speaks (MAI-Voice-2.1-Flash)
// on this account with its managed identity; the deployer runs the spike and the voice benchmark. Entra only: the
// account has disableLocalAuth, so there is no key to leak.
resource apiSpeech 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: account
  name: guid(account.id, apiIdentity.id, speechUser)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', speechUser)
    principalId: apiIdentity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

resource deployerSpeech 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: account
  name: guid(account.id, deployerObjectId, speechUser)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', speechUser)
    principalId: deployerObjectId
    principalType: deployerPrincipalType
  }
}

// --- container registry (no admin user) and Container Apps --------------------------------------------------------
resource acr 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: 'cr${stem}${replace(toLower(envName), '-', '')}${suffix}'
  location: location
  tags: tags
  sku: { name: 'Basic' }
  properties: { adminUserEnabled: false }
}

resource apiPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: acr
  name: guid(acr.id, apiIdentity.id, acrPull)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', acrPull)
    principalId: apiIdentity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

resource deployerPush 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: acr
  name: guid(acr.id, deployerObjectId, acrPush)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', acrPush)
    principalId: deployerObjectId
    principalType: deployerPrincipalType
  }
}

resource cae 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: 'cae-${stem}-${envName}'
  location: location
  tags: tags
  properties: {
    appLogsConfiguration: { destination: 'azure-monitor' }
    vnetConfiguration: { infrastructureSubnetId: '${vnet.id}/subnets/snet-aca', internal: false }
    workloadProfiles: [ { name: 'Consumption', workloadProfileType: 'Consumption' } ]
    zoneRedundant: false
  }
}

resource caeDiag 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  scope: cae
  name: 'to-log-analytics'
  properties: {
    workspaceId: logs.id
    logs: [ { categoryGroup: 'allLogs', enabled: true } ]
  }
}

// The API app: placeholder image until `azd deploy api`; the db hook sets AEGEANOPS_PGHOST after each recreate.
resource api 'Microsoft.App/containerApps@2024-03-01' = {
  name: 'ca-aegeanops-api'
  location: location
  tags: union(tags, { 'azd-service-name': 'api' })
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${apiIdentity.id}': {} } }
  properties: {
    environmentId: cae.id
    workloadProfileName: 'Consumption'
    configuration: {
      ingress: { external: true, targetPort: apiImage == 'mcr.microsoft.com/k8se/quickstart:latest' ? 80 : 8000, transport: 'auto' }
      registries: [ { server: acr.properties.loginServer, identity: apiIdentity.id } ]
    }
    template: {
      containers: [
        {
          name: 'api'
          image: apiImage
          resources: { cpu: json('0.5'), memory: '1Gi' }
          env: [
            { name: 'AZURE_CLIENT_ID', value: apiIdentity.properties.clientId }
            { name: 'AEGEANOPS_PGUSER', value: apiIdentity.name }
            { name: 'AEGEANOPS_PGHOST', value: pgHost }
            { name: 'AEGEANOPS_TENANT_ID', value: tenant().tenantId }
            { name: 'AEGEANOPS_API_CLIENT_ID', value: apiClientId }
            { name: 'AEGEANOPS_FOUNDRY_PROJECT_ENDPOINT', value: 'https://${account.name}.services.ai.azure.com/api/projects/${project.name}' }
            { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', value: appInsights.properties.ConnectionString }
            { name: 'AEGEANOPS_SPEECH_ENDPOINT', value: 'https://${account.properties.customSubDomainName}.cognitiveservices.azure.com' }
          ]
        }
      ]
      scale: { minReplicas: 0, maxReplicas: 2 }
    }
  }
  dependsOn: [ apiPull ]
}

output AZURE_CONTAINER_REGISTRY_ENDPOINT string = acr.properties.loginServer
output AEGEANOPS_FOUNDRY_ACCOUNT string = account.name
output AEGEANOPS_SPEECH_ENDPOINT string = 'https://${account.properties.customSubDomainName}.cognitiveservices.azure.com'
output AEGEANOPS_FOUNDRY_PROJECT string = project.name
output AEGEANOPS_FOUNDRY_PROJECT_ENDPOINT string = 'https://${account.name}.services.ai.azure.com/api/projects/${project.name}'
output AEGEANOPS_CHAT_DEPLOYMENT string = chat.name
output AEGEANOPS_API_IDENTITY_NAME string = apiIdentity.name
output AEGEANOPS_API_IDENTITY_PRINCIPAL_ID string = apiIdentity.properties.principalId
output AEGEANOPS_API_URL string = 'https://${api.properties.configuration.ingress.fqdn}'
output AEGEANOPS_PE_SUBNET_ID string = '${vnet.id}/subnets/snet-pe'
output AEGEANOPS_HDB_ZONE_ID string = hdbZone.id
