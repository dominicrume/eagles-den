// Price Service Aggregator
// Handles connection to Binance for Crypto
// Generates High-Fidelity Synthetic Data with CORRELATION LOGIC

export interface PriceData {
  symbol: string;
  price: number;
  volume: number;
  change: number;
  sector: 'CRYPTO' | 'FX' | 'COMMODITIES' | 'STOCKS' | 'BONDS';
}

const BASE_RATES: Record<string, number> = {
  // FX
  'EUR/USD': 1.0850, 'GBP/USD': 1.2920, 'USD/JPY': 153.40,
  // COMMODITIES
  'XAU/USD': 2340.50, 'XAG/USD': 28.15, 'WTI/OIL': 78.40,
  // STOCKS
  'SPX500': 5210.00, 'US100': 18100.00, 'TSLA': 175.50,
  // BONDS
  'US10Y': 4.450
};

// GLOBAL MARKET HEARTBEAT
// 1.0 = Neutral, >1.0 = Bullish (Risk On), <1.0 = Bearish (Risk Off)
let globalRiskSentiment = 1.0; 

// Simulation State
const marketState: Record<string, number> = { ...BASE_RATES };
const trendState: Record<string, number> = {};

// Update the global sentiment slowly over time
const updateGlobalSentiment = () => {
    // Small random walk for global sentiment
    const shift = (Math.random() - 0.5) * 0.005;
    globalRiskSentiment = Math.max(0.98, Math.min(1.02, globalRiskSentiment + shift));
};

export const getGlobalSentiment = () => globalRiskSentiment;

export const verifyPriceIntegrity = async (pair: string, price: number): Promise<boolean> => {
    // Mock verification against a secondary source
    return new Promise((resolve) => {
        // Simulate API latency
        setTimeout(() => {
            // Return true if price is reasonable (non-zero)
            resolve(price > 0);
        }, 500);
    });
};

export const fetchCryptoPrices = async (symbols: string[]): Promise<PriceData[]> => {
  try {
    const promises = symbols.map(async (symbol) => {
      const rawSymbol = symbol.replace('/', ''); 
      const res = await fetch(`https://api.binance.com/api/v3/ticker/24hr?symbol=${rawSymbol}`);
      const data = await res.json();
      return {
        symbol: symbol,
        price: parseFloat(data.lastPrice),
        volume: parseFloat(data.volume),
        change: parseFloat(data.priceChangePercent),
        sector: 'CRYPTO' as const
      };
    });
    return await Promise.all(promises);
  } catch (error) {
    console.error("Binance API Error", error);
    return [];
  }
};

export const fetchSyntheticPrices = (symbols: string[], sector: 'FX' | 'COMMODITIES' | 'STOCKS' | 'BONDS'): PriceData[] => {
  
  updateGlobalSentiment();

  return symbols.map(symbol => {
    let currentPrice = marketState[symbol] || BASE_RATES[symbol];
    
    // Initialize trend if missing
    if (!trendState[symbol]) trendState[symbol] = (Math.random() - 0.5) * 0.1; 

    // Volatility profiles
    let volatility = 0.0002; 
    if (sector === 'COMMODITIES') volatility = 0.0008;
    if (sector === 'STOCKS') volatility = 0.0012;
    if (sector === 'BONDS') volatility = 0.0001;

    // CORRELATION LOGIC:
    // If Sentiment is Bullish (>1), Stocks/Crypto/Commodities go UP, USD/Bonds might go DOWN/Neutral
    let sentimentBias = 0;
    const deviation = globalRiskSentiment - 1.0; // e.g., +0.01

    if (sector === 'STOCKS' || sector === 'COMMODITIES') {
        sentimentBias = deviation * 0.5; // Positively correlated
    } else if (sector === 'FX' && symbol.includes('USD')) {
        sentimentBias = -deviation * 0.2; // Inverse correlation (DXY logic)
    }

    // Randomly flip trend rarely
    if (Math.random() > 0.95) trendState[symbol] *= -1;

    const noise = (Math.random() - 0.5) * volatility;
    const trendPush = trendState[symbol] * volatility; 
    
    let change = noise + trendPush + (sentimentBias * volatility * 10);
    let newPrice = currentPrice * (1 + change);
    
    // Safety: Strong Mean Reversion
    const base = BASE_RATES[symbol];
    const priceDev = (newPrice - base) / base;
    if (Math.abs(priceDev) > 0.03) { 
       newPrice = newPrice - (priceDev * 0.1 * newPrice);
    }

    marketState[symbol] = newPrice;

    return {
      symbol,
      price: newPrice,
      volume: Math.floor(Math.random() * 500000), 
      change: ((newPrice - base) / base) * 100,
      sector
    };
  });
};

export const fetchMarketBatch = async (mode: string): Promise<PriceData[]> => {
  switch (mode) {
    case 'CRYPTO':
      return fetchCryptoPrices(['BTC/USDT', 'ETH/USDT', 'SOL/USDT', 'BNB/USDT', 'XRP/USDT']);
    case 'FX':
      return fetchSyntheticPrices(['EUR/USD', 'GBP/USD', 'USD/JPY'], 'FX');
    case 'COMMODITIES':
      return fetchSyntheticPrices(['XAU/USD', 'XAG/USD', 'WTI/OIL'], 'COMMODITIES');
    case 'STOCKS':
      return fetchSyntheticPrices(['SPX500', 'US100', 'TSLA'], 'STOCKS');
    case 'BONDS':
      return fetchSyntheticPrices(['US10Y'], 'BONDS');
    default:
      return [];
  }
};