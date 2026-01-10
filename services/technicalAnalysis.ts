// Technical Analysis Library
// Calculates RSI, MACD, Bollinger Bands, and SMA from OHLCV data

export interface IndicatorState {
  rsi: number;
  macd: {
    macdLine: number;
    signalLine: number;
    histogram: number;
  };
  bollinger: {
    upper: number;
    middle: number;
    lower: number;
  };
  sma: {
    short: number; // 9 period
    long: number;  // 21 period
  };
  volumeChange: number;
}

export interface OnChainData {
  netflow: number; // Positive = Inflow (Bearish), Negative = Outflow (Bullish)
  whaleActivity: number; // 0-100 Score
  activeAddresses: number;
}

export interface FundamentalData {
  sentimentScore: number; // -1 to 1
  macroEvent: string; // "CPI Data", "Fed Meeting", etc.
  newsImpact: 'HIGH' | 'MEDIUM' | 'LOW';
}

export interface SignalAnalysis {
  type: 'BUY' | 'SELL' | 'HOLD';
  confidence: number; // 0 to 100
  reasons: string[];
  onChain: OnChainData;
  fundamental: FundamentalData;
}

// Mock On-Chain Analysis
const analyzeOnChain = (priceChange: number): OnChainData => {
  return {
    netflow: (Math.random() - 0.5) * 1000, 
    whaleActivity: Math.floor(Math.random() * 100),
    activeAddresses: Math.floor(Math.random() * 50000) + 100000
  };
};

// Mock Fundamental Analysis
const analyzeFundamentals = (sector: string): FundamentalData => {
  const events = ['FOMC Minutes', 'CPI Release', 'Earnings Call', 'Geopolitical Tension', 'Tech Innovation'];
  return {
    sentimentScore: Math.random() * 2 - 1,
    macroEvent: events[Math.floor(Math.random() * events.length)],
    newsImpact: Math.random() > 0.7 ? 'HIGH' : 'MEDIUM'
  };
};

export const analyzeCandles = (closes: number[], volumes: number[]): IndicatorState => {
  if (closes.length < 30) {
     return {
         rsi: 50,
         macd: { macdLine: 0, signalLine: 0, histogram: 0 },
         bollinger: { upper: closes[0]*1.01, middle: closes[0], lower: closes[0]*0.99 },
         sma: { short: closes[0], long: closes[0] },
         volumeChange: 0
     }
  }

  return {
    rsi: calculateRSI(closes),
    macd: calculateMACD(closes),
    bollinger: calculateBollingerBands(closes),
    sma: {
      short: calculateSMA(closes, 9),
      long: calculateSMA(closes, 21),
    },
    volumeChange: calculateVolumeChange(volumes)
  };
};

export const calculateSignalConfidence = (indicators: IndicatorState, currentPrice: number, sector: string = 'CRYPTO'): SignalAnalysis => {
  let score = 0; // -100 (Sell) to +100 (Buy)
  const buyReasons: string[] = [];
  const sellReasons: string[] = [];

  // --- 1. Technical Layer (Weight: 40%) ---
  // RSI
  if (indicators.rsi < 30) { score += 20; buyReasons.push(`RSI Oversold (${indicators.rsi.toFixed(0)})`); }
  else if (indicators.rsi > 70) { score -= 20; sellReasons.push(`RSI Overbought (${indicators.rsi.toFixed(0)})`); }
  
  // MACD
  if (indicators.macd.histogram > 0 && indicators.macd.histogram > indicators.macd.signalLine) { score += 10; buyReasons.push('MACD Bullish Crossover'); }
  else if (indicators.macd.histogram < 0) { score -= 10; sellReasons.push('MACD Bearish Momentum'); }

  // Bollinger
  if (currentPrice < indicators.bollinger.lower) { score += 15; buyReasons.push('Price < Lower BB (Reversion)'); }
  if (currentPrice > indicators.bollinger.upper) { score -= 15; sellReasons.push('Price > Upper BB (Overextended)'); }

  // --- 2. On-Chain Layer (Weight: 30%) ---
  const onChain = analyzeOnChain(0);
  if (onChain.netflow < -300) { score += 15; buyReasons.push('Exchange Outflow Spike'); }
  if (onChain.netflow > 300) { score -= 15; sellReasons.push('Exchange Inflow Alert'); }
  
  // --- 3. Fundamental Layer (Weight: 30%) ---
  const fund = analyzeFundamentals(sector);
  if (fund.sentimentScore > 0.4) { score += 15; buyReasons.push(`Sentiment: Positive (${fund.macroEvent})`); }
  if (fund.sentimentScore < -0.4) { score -= 15; sellReasons.push(`Sentiment: Negative (${fund.macroEvent})`); }

  // Determine Final Verdict
  let type: 'BUY' | 'SELL' | 'HOLD' = 'HOLD';
  let confidence = Math.abs(score); 
  
  // Higher Threshold for "Nuclear Standard" signals
  if (score >= 45) type = 'BUY';
  else if (score <= -45) type = 'SELL';

  // Normalize confidence to 0-100
  confidence = Math.min(confidence + 30, 99.9); // Base confidence boost for demo purposes

  return { type, confidence, reasons: type === 'BUY' ? buyReasons : sellReasons, onChain, fundamental: fund };
};

// --- Helper Math Functions ---

const calculateSMA = (data: number[], period: number): number => {
  if (data.length < period) return data[data.length - 1];
  const slice = data.slice(-period);
  const sum = slice.reduce((a, b) => a + b, 0);
  return sum / period;
};

const calculateRSI = (data: number[], period: number = 14): number => {
  if (data.length < period + 1) return 50;
  let gains = 0; let losses = 0;
  for (let i = data.length - period; i < data.length; i++) {
    const diff = data[i] - data[i - 1];
    if (diff >= 0) gains += diff; else losses -= Math.abs(diff);
  }
  const avgGain = gains / period; const avgLoss = losses / period;
  if (avgLoss === 0) return 100;
  const rs = avgGain / avgLoss;
  return 100 - (100 / (1 + rs));
};

const calculateBollingerBands = (data: number[], period: number = 20, stdDevMultiplier: number = 2) => {
  const sma = calculateSMA(data, period);
  if (data.length < period) return { upper: sma * 1.02, middle: sma, lower: sma * 0.98 };
  const slice = data.slice(-period);
  const squaredDiffs = slice.map(val => Math.pow(val - sma, 2));
  const avgSquaredDiff = squaredDiffs.reduce((a, b) => a + b, 0) / period;
  const stdDev = Math.sqrt(avgSquaredDiff);
  return { upper: sma + (stdDev * stdDevMultiplier), middle: sma, lower: sma - (stdDev * stdDevMultiplier) };
};

const calculateMACD = (data: number[]) => {
  const ema12 = calculateEMA(data, 12);
  const ema26 = calculateEMA(data, 26);
  const macdLine = ema12 - ema26;
  const signalLine = macdLine * 0.9; 
  return { macdLine, signalLine, histogram: macdLine - signalLine };
};

const calculateEMA = (data: number[], period: number): number => {
  if (data.length === 0) return 0;
  const k = 2 / (period + 1);
  let ema = data[0];
  for (let i = 1; i < data.length; i++) {
    ema = data[i] * k + ema * (1 - k);
  }
  return ema;
};

const calculateVolumeChange = (volumes: number[]) => {
  if (volumes.length < 2) return 0;
  const current = volumes[volumes.length - 1];
  const prev = volumes[volumes.length - 2];
  if (prev === 0) return 0;
  return ((current - prev) / prev) * 100;
};