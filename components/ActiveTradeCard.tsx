import React from 'react';
import { TradePosition } from '../services/mockService';
import { TrendingUp, TrendingDown } from 'lucide-react';

interface Props {
  trade: TradePosition;
  currentPrice: number;
}

export const ActiveTradeCard: React.FC<Props> = ({ trade, currentPrice }) => {
  const entry = trade.entryPrice;
  const pnl = trade.type === 'BUY' 
    ? (currentPrice - entry) / entry * 100 
    : (entry - currentPrice) / entry * 100;

  const isWin = pnl >= 0;
  
  // Progress Logic
  const targetDiff = Math.abs(trade.tp3 - entry);
  const currentDiff = Math.abs(currentPrice - entry);
  let progress = (currentDiff / targetDiff) * 100;
  if ((trade.type === 'BUY' && currentPrice < entry) || (trade.type === 'SELL' && currentPrice > entry)) progress = 2;
  progress = Math.min(progress, 100);

  return (
    <div className="bg-[#2c2c2e] rounded-2xl p-4 relative overflow-hidden group">
       {/* Background accent */}
       <div className={`absolute top-0 left-0 w-1 h-full ${trade.type === 'BUY' ? 'bg-green-500' : 'bg-red-500'}`}></div>

       <div className="flex justify-between items-start mb-3 pl-2">
          <div>
             <div className="flex items-center gap-2 mb-0.5">
                <span className="font-bold text-white tracking-wide">{trade.pair}</span>
                <span className={`text-[10px] font-bold px-1.5 py-0.5 rounded ${trade.type === 'BUY' ? 'bg-green-500/20 text-green-400' : 'bg-red-500/20 text-red-400'}`}>
                    {trade.type}
                </span>
             </div>
             <div className="text-[10px] text-gray-500 font-mono">
                Entry: {trade.entryPrice.toFixed(4)}
             </div>
          </div>
          <div className="text-right">
              <div className={`text-sm font-bold font-mono ${isWin ? 'text-green-400' : 'text-red-400'}`}>
                 {isWin ? '+' : ''}{pnl.toFixed(2)}%
              </div>
          </div>
       </div>

       {/* Progress Bar */}
       <div className="pl-2">
           <div className="w-full bg-black/40 h-1.5 rounded-full overflow-hidden">
               <div 
                 className={`h-full rounded-full transition-all duration-700 ${isWin ? 'bg-green-500' : 'bg-red-500'}`} 
                 style={{ width: `${progress}%` }}
               ></div>
           </div>
           
           <div className="flex justify-between mt-2">
               <div className="flex gap-1">
                   {/* Status Pills */}
                   <span className={`text-[9px] font-bold px-1.5 rounded-md transition-colors ${trade.status === 'TP1' || trade.status === 'TP2' || trade.status === 'TP3' ? 'bg-green-500/20 text-green-400' : 'bg-[#3a3a3c] text-gray-600'}`}>TP1</span>
                   <span className={`text-[9px] font-bold px-1.5 rounded-md transition-colors ${trade.status === 'TP2' || trade.status === 'TP3' ? 'bg-green-500/20 text-green-400' : 'bg-[#3a3a3c] text-gray-600'}`}>TP2</span>
                   <span className={`text-[9px] font-bold px-1.5 rounded-md transition-colors ${trade.status === 'TP3' ? 'bg-green-500/20 text-green-400' : 'bg-[#3a3a3c] text-gray-600'}`}>TP3</span>
               </div>
           </div>
       </div>
    </div>
  );
};