import { LogEntry } from "../components/LiveFeed";
import { IndicatorState } from "./technicalAnalysis";

export interface TradePosition {
  id: string;
  pair: string;
  type: 'BUY' | 'SELL';
  entryPrice: number;
  sl: number;
  tp1: number;
  tp2: number;
  tp3: number;
  startTime: number;
  status: 'OPEN' | 'TP1' | 'TP2' | 'TP3' | 'CLOSED_WIN' | 'CLOSED_LOSS';
  pnlPercent: number;
}

// Function to generate the Trade Signal
export const generateTechnicalSignalLog = (
  phoneNumber: string, 
  realPrice: number,
  pairName: string,
  type: 'BUY' | 'SELL',
  reason: string,
  indicators: IndicatorState,
  confidence: number
): { log: LogEntry, trade: TradePosition } => {
  
  const isCrypto = pairName.includes('USDT');
  
  // Adjusted for tighter scalping demos
  const slPercent = 0.004; // 0.4% SL
  const tp1Percent = 0.003; // 0.3% TP1
  const tp2Percent = 0.008; // 0.8% TP2
  const tp3Percent = 0.015; // 1.5% TP3

  let sl, tp1, tp2, tp3, entryZone;
  const entryLow = realPrice * 0.9999;
  const entryHigh = realPrice * 1.0001;

  if (type === 'BUY') {
    sl = realPrice * (1 - slPercent);
    tp1 = realPrice * (1 + tp1Percent);
    tp2 = realPrice * (1 + tp2Percent);
    tp3 = realPrice * (1 + tp3Percent);
    entryZone = `$${entryLow.toFixed(2)} - $${entryHigh.toFixed(2)}`;
  } else {
    sl = realPrice * (1 + slPercent);
    tp1 = realPrice * (1 - tp1Percent);
    tp2 = realPrice * (1 - tp2Percent);
    tp3 = realPrice * (1 - tp3Percent);
    entryZone = `$${entryHigh.toFixed(2)} - $${entryLow.toFixed(2)}`;
  }

  const emoji = type === 'BUY' ? '🟢' : '🔴';
  const direction = type === 'BUY' ? 'BUY 📈' : 'SELL 📉';

  const rawMsg = `*EaglesDen AI* 🦅\n` +
    `*${pairName}* | ${direction}\n` +
    `Price: $${realPrice.toFixed(4)}\n` +
    `Confidence: ${confidence.toFixed(1)}%\n\n` +
    `🎯 *TP1:* $${tp1.toFixed(4)}\n` +
    `🚀 *TP2:* $${tp2.toFixed(4)}\n` +
    `🌕 *TP3:* $${tp3.toFixed(4)}\n` +
    `🛡️ *SL:* $${sl.toFixed(4)}`;

  const trade: TradePosition = {
    id: Math.random().toString(36).substr(2, 9),
    pair: pairName,
    type,
    entryPrice: realPrice,
    sl,
    tp1,
    tp2,
    tp3,
    startTime: Date.now(),
    status: 'OPEN',
    pnlPercent: 0
  };

  const log: LogEntry = {
    id: trade.id,
    timestamp: new Date().toLocaleTimeString(),
    message: `${emoji} SIGNAL: ${pairName} ${direction} @ $${realPrice.toFixed(4)}`,
    rawMessage: rawMsg,
    type: 'success',
    source: 'EAGLE-AI',
    status: 'idle'
  };

  return { log, trade };
};

// Check if a trade hit TP or SL
export const checkTradeStatus = (trade: TradePosition, currentPrice: number): { status: string, log?: LogEntry } | null => {
  
  // Calculate PnL
  const pnl = trade.type === 'BUY' 
    ? (currentPrice - trade.entryPrice) / trade.entryPrice * 100
    : (trade.entryPrice - currentPrice) / trade.entryPrice * 100;
  
  const isBuy = trade.type === 'BUY';

  // STOP LOSS LOGIC
  if ((isBuy && currentPrice <= trade.sl) || (!isBuy && currentPrice >= trade.sl)) {
     if (trade.status === 'CLOSED_LOSS') return null;
     return {
       status: 'CLOSED_LOSS',
       log: {
         id: Date.now().toString(),
         timestamp: new Date().toLocaleTimeString(),
         message: `🛑 SL HIT: ${trade.pair} closed at loss (${pnl.toFixed(2)}%)`,
         rawMessage: `*SL HIT* 🛑 ${trade.pair}\nClosed at ${pnl.toFixed(2)}% loss.\nWaiting for next setup.`,
         type: 'error',
         source: 'MANAGER',
         status: 'idle'
       }
     };
  }

  // TAKE PROFIT LOGIC (Sequential)

  // Hit TP1?
  if (trade.status === 'OPEN') {
     const hit = isBuy ? currentPrice >= trade.tp1 : currentPrice <= trade.tp1;
     if (hit) {
       return {
         status: 'TP1',
         log: {
            id: Date.now().toString(),
            timestamp: new Date().toLocaleTimeString(),
            message: `💰 TP1 HIT: ${trade.pair} +${pnl.toFixed(2)}%`,
            rawMessage: `*TP1 SMASHED* 💰 ${trade.pair}\nPrice: $${currentPrice.toFixed(4)}\nProfit: +${pnl.toFixed(2)}%\n\nMove SL to Breakeven!`,
            type: 'profit',
            source: 'MANAGER',
            status: 'idle'
         }
       }
     }
  }

  // Hit TP2?
  if (trade.status === 'TP1') {
    const hit = isBuy ? currentPrice >= trade.tp2 : currentPrice <= trade.tp2;
    if (hit) {
      return {
        status: 'TP2',
        log: {
           id: Date.now().toString(),
           timestamp: new Date().toLocaleTimeString(),
           message: `🚀 TP2 HIT: ${trade.pair} +${pnl.toFixed(2)}%`,
           rawMessage: `*TP2 HIT* 🚀 ${trade.pair}\nPrice: $${currentPrice.toFixed(4)}\nProfit: +${pnl.toFixed(2)}%\n\nTrailing Stop Active!`,
           type: 'profit',
           source: 'MANAGER',
           status: 'idle'
        }
      }
    }
  }

  // Hit TP3?
  if (trade.status === 'TP2') {
    const hit = isBuy ? currentPrice >= trade.tp3 : currentPrice <= trade.tp3;
    if (hit) {
      return {
        status: 'TP3',
        log: {
           id: Date.now().toString(),
           timestamp: new Date().toLocaleTimeString(),
           message: `🌕 TP3 HIT: ${trade.pair} +${pnl.toFixed(2)}% (MAX WIN)`,
           rawMessage: `*TP3 MOONSHOT* 🌕 ${trade.pair}\nPrice: $${currentPrice.toFixed(4)}\nProfit: +${pnl.toFixed(2)}%\n\nTrade Complete. What a win! 🦅`,
           type: 'profit',
           source: 'MANAGER',
           status: 'idle'
        }
      }
    }
  }

  return null;
};