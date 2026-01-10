import React, { useEffect, useState, useRef } from 'react';
import { AreaChart, Area, ResponsiveContainer, YAxis } from 'recharts';

interface DataPoint {
  time: string;
  price: number;
}

interface Props {
  isRunning: boolean;
  currentPrice: number;
  pair?: string;
}

export const MarketChart: React.FC<Props> = ({ isRunning, currentPrice, pair }) => {
  const [data, setData] = useState<DataPoint[]>([]);
  const prevPair = useRef<string | undefined>(pair);
  const lastUpdate = useRef<number>(0);

  // Initialize with some data so it's not blank
  useEffect(() => {
    if (data.length === 0 && currentPrice > 0) {
      const initialData: DataPoint[] = [];
      let p = currentPrice;
      // Generate 50 points of history leading up to current price
      for (let i = 50; i > 0; i--) {
        p = p * (1 - (Math.random() - 0.5) * 0.002);
        initialData.unshift({ time: `-${i}m`, price: p });
      }
      initialData.push({ time: 'now', price: currentPrice });
      setData(initialData);
    }
  }, [currentPrice]);

  useEffect(() => {
    if (pair !== prevPair.current) {
      // New pair, reset but keep some structure
      setData([]); 
      prevPair.current = pair;
    }
  }, [pair]);

  useEffect(() => {
    if (currentPrice === 0) return;
    
    // Throttle updates to avoid chart jitter
    const now = Date.now();
    if (now - lastUpdate.current > 1000) {
        setData(prev => {
            const newData = [...prev, { time: 'now', price: currentPrice }];
            return newData.slice(-60); // Keep last 60 points
        });
        lastUpdate.current = now;
    }
  }, [currentPrice, isRunning]);

  if (currentPrice === 0 && data.length === 0) {
      return (
          <div className="w-full h-full flex items-center justify-center">
              <div className="text-afi-muted text-xs animate-pulse">ESTABLISHING DATA LINK...</div>
          </div>
      );
  }

  const min = Math.min(...data.map(d => d.price)) * 0.999;
  const max = Math.max(...data.map(d => d.price)) * 1.001;

  return (
    <div className="w-full h-full">
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={data}>
          <defs>
            <linearGradient id="colorPrice" x1="0" y1="0" x2="0" y2="1">
              <stop offset="5%" stopColor="#FFD700" stopOpacity={0.2}/>
              <stop offset="95%" stopColor="#FFD700" stopOpacity={0}/>
            </linearGradient>
          </defs>
          <YAxis domain={[min, max]} hide={true} />
          <Area 
            type="monotone" 
            dataKey="price" 
            stroke="#FFD700" 
            strokeWidth={2}
            fill="url(#colorPrice)" 
            isAnimationActive={false}
          />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  );
};