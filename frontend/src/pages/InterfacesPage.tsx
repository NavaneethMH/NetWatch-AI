import React from 'react';
import type { NetworkThroughput, SystemTelemetry } from '../types/telemetry';
import { InterfacesTable } from '../components/tables/InterfacesTable';
import { Layers } from 'lucide-react';
import { PageHeader } from '../components/ui/PageHeader';

interface InterfacesPageProps {
  system: SystemTelemetry | null;
  network: NetworkThroughput | null;
  isOffline: boolean;
}

export const InterfacesPage: React.FC<InterfacesPageProps> = ({ system, network, isOffline }) => (
  <div className="noc-page-container">
    <PageHeader
      icon={Layers}
      title="Interfaces"
      subtitle="Every network adapter on this host, with its addresses and live traffic."
    />
    <InterfacesTable
      interfaces={system?.interfaces ?? []}
      throughputList={network?.interfaces ?? []}
      hasData={system !== null}
      isOffline={isOffline}
    />
  </div>
);
