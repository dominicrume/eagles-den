import React, { useState, useEffect } from 'react';
import { DollarSign, TrendingUp, Activity, PieChart } from 'lucide-react';

export const AnalyticsPanel: React.FC<{ isRunning: boolean }> = ({ isRunning }) => {
  const [metrics, setMetrics] = useState({
    portfolioValue: 12450.00,
    dailyPnL: 0,
    unrealizedPnL: 0,
    winRate: 68.5,
    openTrades: 0
  });

  useEffect(() => {
    // Initial mock data setup
    setMetrics(prev => ({
       ...prev,
       dailyPnL: 124.50,
       unrealizedPnL: 45.20,
       openTrades: 0
    }));

    if (!isRunning) return;

    const interval = setInterval(() => {
      setMetrics(prev => {
        const jitter = (Math.random() - 0.5) * 10;
        const pnlJitter = (Math.random() - 0.45) * 5; // Slight positive bias for demo
        
        return {
          ...prev,
          portfolioValue: prev.portfolioValue + pnlJitter,
          dailyPnL: prev.dailyPnL + pnlJitter,
          unrealizedPnL: prev.unrealizedPnL + (Math.random() - 0.5) * 2,
          openTrades: Math.floor(Math.random() * 3) + 1 // Simulate 1-3 active trades
        };
      });
    }, 2000);

    return () => clearInterval(interval);
  }, [isRunning]);

  return (
    <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
      {/* Portfolio Value */}
      <div className="bg-afi-panel border border-white/10 p-4 rounded-xl relative overflow-hidden">
        <div className="flex items-center gap-2 text-afi-muted text-xs uppercase tracking-widest mb-1">
          <DollarSign size={14} /> Portfolio Value
        </div>
        <div className="text-2xl font-mono font-bold text-white">
          ${metrics.portfolioValue.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
        </div>
        <div className="text-xs text-afi-accent flex items-center gap-1 mt-1">
          <TrendingUp size={12} /> +2.4% this week
        </div>
      </div>

      {/* Daily P&L */}
      <div className="bg-afi-panel border border-white/10 p-4 rounded-xl">
        <div className="flex items-center gap-2 text-afi-muted text-xs uppercase tracking-widest mb-1">
          <Activity size={14} /> Daily P&L
        </div>
        <div className={`text-2xl font-mono font-bold ${metrics.dailyPnL >= 0 ? 'text-afi-accent' : 'text-afi-danger'}`}>
          {metrics.dailyPnL >= 0 ? '+' : ''}{metrics.dailyPnL.toFixed(2)}
        </div>
        <div className="text-xs text-afi-muted mt-1">
          Realized gains (Session)
        </div>
      </div>

      {/* Win Rate */}
      <div className="bg-afi-panel border border-white/10 p-4 rounded-xl">
        <div className="flex items-center gap-2 text-afi-muted text-xs uppercase tracking-widest mb-1">
          <PieChart size={14} /> Win Rate (24h)
        </div>
        <div className="text-2xl font-mono font-bold text-white">
          {metrics.winRate}%
        </div>
        <div className="w-full bg-white/10 h-1 mt-3 rounded-full overflow-hidden">
          <div className="bg-afi-accent h-full" style={{ width: `${metrics.winRate}%` }}></div>
        </div>
      </div>

      {/* Open Positions */}
      <div className="bg-afi-panel border border-white/10 p-4 rounded-xl">
        <div className="flex items-center gap-2 text-afi-muted text-xs uppercase tracking-widest mb-1">
          <Activity size={14} /> Open Positions
        </div>
        <div className="text-2xl font-mono font-bold text-white">
          {metrics.openTrades}
        </div>
        <div className="text-xs text-afi-muted mt-1">
            Active LogicCore signals
        </div>
      </div>
    </div>
  );
};