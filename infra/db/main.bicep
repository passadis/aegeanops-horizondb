// AegeanOps db layer: HorizonDB cluster, pool, Entra-only auth, AI Model Management, parameter group, and the
// private endpoints from the core VNet. Up and down per work session (no Stop/Start in Sweden Central): use
// scripts/db-up.sh and scripts/db-down.sh, never `azd down db` (layers share the resource group).
// Promoted from spikes/01-provision + spikes/04-agent-db/pe.bicep. API pinned to 2026-10-01-preview (ADR 0001).

targetScope = 'resourceGroup'

@description('Region. HorizonDB, hosted agents and MAI speech are all listed for Sweden Central.')
param location string = 'swedencentral'

@description('Cluster name: lowercase letters, digits, hyphens; max 58.')
@maxLength(58)
param clusterName string = 'hdb-aegeanops-m4'

@description('Object ID of the Entra principal that becomes the cluster Entra administrator (the deploying user).')
param entraAdminObjectId string

@description('UPN (user) or display name (group/SP) of that principal.')
param entraAdminPrincipalName string

@allowed(['User', 'Group', 'ServicePrincipal'])
param entraAdminPrincipalType string = 'User'

@description('Public IPv4 of the developer workstation. Only this address is allowed through the firewall.')
param clientIpAddress string

@minValue(1)
@maxValue(2)
@description('Node count. 1 = writer only (HA Disabled). 2 = writer + reader (HA AnyZone). Cost guard: max 2.')
param nodeCount int = 1

@description('Processor from the capabilities API (Sweden Central recommends Intel).')
@allowed(['Intel', 'AMD'])
param computeProcessor string = 'Intel'

@description('Explicitly declare password auth Disabled. Spike question B3: does Entra-only work without a passwordMethod at all?')
param declarePasswordDisabled bool = true

@description('Value of the expires tag (yyyy-mm-dd). Default: 30 days from the deployment.')
param expires string = dateTimeAdd(utcNow(), 'P30D', 'yyyy-MM-dd')

@description('Private endpoint subnet and private DNS zone from the core layer.')
param peSubnetId string
param zoneId string

@description('True on every run after the first. Then the cluster is declared with AI Model Management Enabled and the pool with the custom parameter group, so a re-run does not reset either (Disabled drops azure_ai; a pool PUT without parameterGroup would fall back to the default group).')
param clusterExists bool = false

var tags = {
  project: 'aegeanops'
  purpose: 'demo'
  expires: expires
}

var poolName = '${clusterName}-pool'
var paramGroupName = '${clusterName}-pg17'
// String id, not paramGroup.id: a symbolic reference would make the pool wait for the group, but the group must
// be written LAST. Changing an attached group restarts the pool by itself and puts the cluster in 'Updating';
// any cluster/pool write overlapping that fails with ClusterNotReady (BLOG_NOTES 2026-12-28).
var paramGroupId = resourceId('Microsoft.HorizonDb/parameterGroups', paramGroupName)

resource cluster 'Microsoft.HorizonDb/clusters@2026-10-01-preview' = {
  name: clusterName
  location: location
  tags: tags
  properties: {
    postgreSqlVersion: '17'
    network: {
      publicAccess: 'Enabled'
    }
    backup: {
      geoRedundancy: 'Disabled'
      retentionDays: 7
    }
    // Enabling AI Model Management at creation fails (no pool yet): first run uses aimm.bicep after the pool.
    aiModelManagement: clusterExists ? 'Enabled' : 'Disabled'
  }
}

resource pool 'Microsoft.HorizonDb/clusters/pools@2026-10-01-preview' = {
  parent: cluster
  name: poolName
  properties: union({
    computeModel: {
      type: 'Provisioned'
      computeProcessor: computeProcessor
      computeGeneration: 1
      vCores: 2
    }
    nodeCount: nodeCount
    highAvailability: {
      mode: nodeCount == 1 ? 'Disabled' : 'AnyZone'
    }
  }, clusterExists ? {
    // Pool creation accepts only the default group; on later runs keep the custom one attached.
    parameterGroup: {
      parameterGroupResourceId: paramGroupId
      applyMethod: 'PendingReboot'
    }
  } : {})
}

resource entraAuth 'Microsoft.HorizonDb/clusters/authentications@2026-10-01-preview' = {
  parent: cluster
  name: 'microsoftEntra'
  properties: {
    state: 'Enabled'
  }
  dependsOn: [
    clientRule // serialize cluster operations: pool -> firewall -> Entra -> admin -> password off -> AI
  ]
}

resource entraAdmin 'Microsoft.HorizonDb/clusters/microsoftEntraAdministrators@2026-10-01-preview' = {
  parent: cluster
  name: entraAdminObjectId
  properties: {
    principalName: entraAdminPrincipalName
    principalType: entraAdminPrincipalType
    tenantId: tenant().tenantId
  }
  dependsOn: [
    entraAuth
  ]
}

// No administratorLogin / password anywhere. Declares password auth off explicitly.
resource passwordOff 'Microsoft.HorizonDb/clusters/authentications@2026-10-01-preview' = if (declarePasswordDisabled) {
  parent: cluster
  name: 'passwordMethod'
  properties: {
    state: 'Disabled'
  }
  dependsOn: [
    entraAdmin
  ]
}

resource clientRule 'Microsoft.HorizonDb/clusters/pools/firewallRules@2026-10-01-preview' = {
  parent: pool
  name: 'dev-workstation'
  properties: {
    description: 'Developer workstation (migrations, tests)'
    startIpAddress: clientIpAddress
    endIpAddress: clientIpAddress
  }
}

// Custom parameter group: created here, attached to the pool by hook.py (not accepted at pool creation).
// azure.extensions replaces the allow list, so it must be complete.
// pg_durable.database / cron.database_name are static. The app database is 'postgres': AI Model Management
// registers its managed models only there (BLOG_NOTES 2026-12-28). Declared explicitly so the intent is visible.
resource paramGroup 'Microsoft.HorizonDb/parameterGroups@2026-10-01-preview' = {
  name: paramGroupName
  location: location
  tags: tags
  properties: {
    description: 'AegeanOps: AI pipeline, graph, BM25 and cron extensions'
    postgreSqlVersion: '17'
    parameters: [
      {
        name: 'azure.extensions'
        value: 'vector,pg_diskann,azure_ai,pg_durable,age,pg_textsearch,pg_cron'
      }
      {
        name: 'shared_preload_libraries'
        value: 'pg_durable,age,pg_textsearch,pg_cron'
      }
      {
        name: 'pg_durable.database'
        value: 'postgres'
      }
      {
        name: 'cron.database_name'
        value: 'postgres'
      }
    ]
  }
  dependsOn: [
    passwordOff
    entraAdmin
    clientRule
    aimm
  ]
}

module aimm 'aimm.bicep' = if (!clusterExists) {
  name: 'aimm-${clusterName}'
  params: {
    clusterName: clusterName
    location: location
    tags: tags
  }
  dependsOn: [
    passwordOff
    entraAdmin
  ]
}

// Private endpoints last: they need an active pool, and a cluster write overlapping the parameter group change fails
// with ClusterNotReady. Group IDs (Learn, concepts-network-private-link): cluster name = read-write, pool = read-only.
var peTargets = [
  { name: 'pe-hdb-rw', groupId: clusterName }
  { name: 'pe-hdb-ro', groupId: poolName }
]

resource pes 'Microsoft.Network/privateEndpoints@2024-05-01' = [for t in peTargets: {
  name: t.name
  location: location
  tags: tags
  properties: {
    subnet: { id: peSubnetId }
    customNetworkInterfaceName: '${t.name}-nic'
    privateLinkServiceConnections: [
      {
        name: t.name
        properties: {
          privateLinkServiceId: cluster.id
          groupIds: [ t.groupId ]
        }
      }
    ]
  }
  dependsOn: [ paramGroup ]
}]

resource zoneGroups 'Microsoft.Network/privateEndpoints/privateDnsZoneGroups@2024-05-01' = [for (t, i) in peTargets: {
  parent: pes[i]
  name: 'default'
  properties: {
    privateDnsZoneConfigs: [ { name: 'horizondb', properties: { privateDnsZoneId: zoneId } } ]
  }
}]

output AEGEANOPS_CLUSTER string = cluster.name
output AEGEANOPS_POOL string = pool.name
output AEGEANOPS_PARAMETER_GROUP_ID string = paramGroup.id
