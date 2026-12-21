import {
  Activity, Box, BrainCircuit, FlaskConical, LayoutDashboard, Network, Search, Server,
} from 'lucide-react';
import type { LucideIcon } from 'lucide-react';

export interface Destination {
  path: string;
  title: string;
  icon: LucideIcon;
  group: 'Monitoring' | 'System';
  description?: string;
}

export const destinations: Destination[] = [
  { path: '/', title: 'Live Overview', icon: LayoutDashboard, group: 'Monitoring' },
  {
    path: '/transaction-lab', title: 'DeFi Transaction Lab', icon: FlaskConical, group: 'Monitoring',
    description: 'Run predefined DeFi scenarios and follow their resulting transactions and predictions.',
  },
  {
    path: '/transaction-network', title: 'Live Transaction Network', icon: Network, group: 'Monitoring',
    description: 'Explore flows between wallets and trace canonical transactions across the network.',
  },
  {
    path: '/investigation', title: 'Investigation Center', icon: Search, group: 'Monitoring',
    description: 'Review experimental alerts with their event history, model evidence, and associated proof.',
  },
  {
    path: '/blockchain-audit', title: 'Blockchain Audit', icon: Box, group: 'Monitoring',
    description: 'Inspect anchoring receipts and verify evidence against the on-chain registry.',
  },
  {
    path: '/ml-data-quality', title: 'Machine Learning & Data Quality', icon: BrainCircuit, group: 'System',
    description: 'Review model calibration, feature coverage, and distribution changes.',
  },
  {
    path: '/infrastructure', title: 'Infrastructure Monitoring', icon: Server, group: 'System',
    description: 'Inspect dependencies, checkpoints, consumer lag, and outstanding work.',
  },
];

export const unknownPage: Destination = {
  path: '*', title: 'Page not found', icon: Activity, group: 'Monitoring',
};
