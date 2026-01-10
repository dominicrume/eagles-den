import { PriceData, fetchSyntheticPrices } from './priceService';

type PriceCallback = (data: PriceData) => void;

class WebSocketService {
  private ws: WebSocket | null = null;
  private subscribers: PriceCallback[] = [];
  private syntheticInterval: any = null;
  private activeSector: string = 'CRYPTO';
  private activeSymbols: string[] = [];

  // BINANCE CONFIG
  private readonly BINANCE_WS_BASE = 'wss://stream.binance.com:9443/ws';

  constructor() {}

  public connect(sector: string, symbols: string[], callback: PriceCallback) {
    this.disconnect(); // Clear previous connections
    this.activeSector = sector;
    this.activeSymbols = symbols;
    this.subscribers.push(callback);

    if (sector === 'CRYPTO') {
      this.connectBinance(symbols);
    } else {
      this.connectSyntheticStream(symbols, sector);
    }
  }

  private connectBinance(symbols: string[]) {
    // Format: btcusdt@ticker/ethusdt@ticker
    const streams = symbols.map(s => `${s.replace('/', '').toLowerCase()}@ticker`).join('/');
    const url = `${this.BINANCE_WS_BASE}/${streams}`;

    this.ws = new WebSocket(url);

    this.ws.onopen = () => {
      console.log('🔌 Crypto WebSocket Connected');
    };

    this.ws.onmessage = (event) => {
      const msg = JSON.parse(event.data);
      // Binance Ticker Payload Mapping
      // s: symbol, c: last price, v: volume, P: price change percent
      if (msg.s && msg.c) {
        const symbolFormatted = this.formatBinanceSymbol(msg.s);
        const data: PriceData = {
          symbol: symbolFormatted,
          price: parseFloat(msg.c),
          volume: parseFloat(msg.v),
          change: parseFloat(msg.P),
          sector: 'CRYPTO'
        };
        this.notifySubscribers(data);
      }
    };

    this.ws.onerror = (err) => {
      console.error('WebSocket Error:', err);
      // Simple reconnection logic could go here
    };

    this.ws.onclose = () => {
      console.log('Crypto WebSocket Closed');
    };
  }

  private connectSyntheticStream(symbols: string[], sector: string) {
    console.log(`🔌 Starting Synthetic Stream for ${sector}`);
    
    // Run high-frequency updates (500ms) to mimic real-time market noise
    this.syntheticInterval = setInterval(() => {
      const prices = fetchSyntheticPrices(symbols, sector as any);
      prices.forEach(data => this.notifySubscribers(data));
    }, 1000); 
  }

  private notifySubscribers(data: PriceData) {
    this.subscribers.forEach(cb => cb(data));
  }

  public disconnect() {
    if (this.ws) {
      this.ws.close();
      this.ws = null;
    }
    if (this.syntheticInterval) {
      clearInterval(this.syntheticInterval);
      this.syntheticInterval = null;
    }
    this.subscribers = [];
  }

  // Helper to turn BTCUSDT -> BTC/USDT
  private formatBinanceSymbol(raw: string): string {
    if (raw.endsWith('USDT')) return raw.replace('USDT', '/USDT');
    if (raw.endsWith('BTC')) return raw.replace('BTC', '/BTC');
    return raw;
  }
}

export const webSocketService = new WebSocketService();
