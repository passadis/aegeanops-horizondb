// Re-PUTs the cluster with AI Model Management enabled.
// Must run after a read-write pool exists: enabling it at cluster creation fails with
// OperationNotSupported "headless cluster (AI Model Management requires at least one read-write pool)".

param clusterName string
param location string
param tags object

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
    aiModelManagement: 'Enabled'
  }
}

output aiModelManagement string = cluster.properties.aiModelManagement
