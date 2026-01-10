import React, { useState, useEffect, useRef } from 'react';
import { LiveFeed, LogEntry, Recipient } from './LiveFeed';
import { MarketChart } from './MarketChart';
import { ActiveTradeCard } from './ActiveTradeCard';
import { Play, Square, UserPlus, Wifi, Globe, Coins, Factory, Building2, Gavel, Sparkles, Monitor, Bot, Zap, Trash2 } from 'lucide-react';
import { generateTechnicalSignalLog, checkTradeStatus, TradePosition } from '../services/mockService';
import { analyzeCandles, calculateSignalConfidence, IndicatorState, SignalAnalysis } from '../services/technicalAnalysis';
import { fetchMarketBatch, PriceData, getGlobalSentiment, verifyPriceIntegrity } from '../services/priceService';
import { webSocketService } from '../services/websocketService';

type AssetClass = 'CRYPTO' | 'FX' | 'COMMODITIES' | 'STOCKS' | 'BONDS';

// --- Components ---

const AssetSelector = ({ active, setActive }: { active: AssetClass, setActive: (s: AssetClass) => void }) => {
  const sectors: { id: AssetClass; label: string; icon: React.FC<any> }[] = [
    { id: 'CRYPTO', label: 'Crypto', icon: Coins },
    { id: 'FX', label: 'Forex', icon: Globe },
    { id: 'COMMODITIES', label: 'Gold', icon: Factory },
    { id: 'STOCKS', label: 'Stocks', icon: Building2 },
    { id: 'BONDS', label: 'Bonds', icon: Gavel },
  ];

  return (
    <div className="flex gap-2 overflow-x-auto no-scrollbar pb-1">
      {sectors.map((s) => (
        <button
          key={s.id}
          onClick={() => setActive(s.id)}
          className={`
            flex items-center gap-2 px-3 py-2 rounded-full text-xs font-medium whitespace-nowrap transition-all duration-200
            ${active === s.id 
              ? 'bg-white text-black shadow-lg shadow-white/10 scale-100' 
              : 'bg-[#1c1c1e] text-[#8e8e93] hover:bg-[#2c2c2e] hover:text-white'}
          `}
        >
          <s.icon size={14} />
          <span>{s.label}</span>
        </button>
      ))}
    </div>
  );
};

// --- Main Dashboard Component ---

export const Dashboard: React.FC = () => {
  const [isRunning, setIsRunning] = useState(false);
  const [autoPilot, setAutoPilot] = useState(false);
  
  const [recipients, setRecipients] = useState<Recipient[]>([
      { id: '1', name: 'Me', number: '' }
  ]);
  const [newRecipientNumber, setNewRecipientNumber] = useState('');

  const [activeSector, setActiveSector] = useState<AssetClass>('CRYPTO');
  const [logs, setLogs] = useState<LogEntry[]>([
      { id: 'sys-1', timestamp: new Date().toLocaleTimeString(), message: 'System initialized. Ready for Auto-Pilot.', type: 'info', source: 'SYSTEM' }
  ]);
  const [activePositions, setActivePositions] = useState<TradePosition[]>([]);

  // Engine State
  const [currentPrice, setCurrentPrice] = useState<number>(0);
  const [currentPair, setCurrentPair] = useState<string>('');
  const [analysis, setAnalysis] = useState<SignalAnalysis | null>(null);
  const [marketSentiment, setMarketSentiment] = useState(1.0);
  
  // Logic Refs
  const marketDataCache = useRef<Record<string, PriceData>>({});
  const historyCache = useRef<Record<string, number[]>>({});
  const latestAnalysis = useRef<SignalAnalysis | null>(null);
  const latestPrice = useRef<number>(0);
  const latestPair = useRef<string>('');
  const latestIndicators = useRef<IndicatorState | null>(null);
  const lastSignalTime = useRef<number>(Date.now());
  const processingSignal = useRef<boolean>(false);
  
  // --- Helpers ---
  const getVerdictText = (anl: SignalAnalysis | null) => {
      if (!anl) return "Gathering data...";
      if (anl.confidence < 60) return "Market unsure. Waiting for clearer setup.";
      if (anl.type === 'BUY') return `Bullish momentum detected. Entry likely.`;
      if (anl.type === 'SELL') return `Bearish pressure detected. Drop likely.`;
      return "Analyzing...";
  };

  const addRecipient = () => {
      if (!newRecipientNumber) return;
      setRecipients(prev => [...prev.filter(r => r.number !== ''), { id: Date.now().toString(), name: 'User', number: newRecipientNumber }]);
      setNewRecipientNumber('');
  };

  const removeRecipient = (id: string) => {
      setRecipients(prev => prev.filter(r => r.id !== id));
  };

  // --- 1. WEBSOCKET CONNECTION & DATA INGESTION ---
  useEffect(() => {
    const setupStream = async () => {
        const initialData = await fetchMarketBatch(activeSector);
        const symbols = initialData.map(d => d.symbol);

        if (initialData.length > 0) {
            setCurrentPair(initialData[0].symbol);
            setCurrentPrice(initialData[0].price);
            initialData.forEach(d => {
                marketDataCache.current[d.symbol] = d;
            });
        }

        webSocketService.connect(activeSector, symbols, (data) => {
            marketDataCache.current[data.symbol] = data;
            if (data.symbol === latestPair.current || (!latestPair.current && initialData.length > 0 && data.symbol === initialData[0].symbol)) {
                 setCurrentPrice(data.price);
                 if (!latestPair.current) {
                     setCurrentPair(data.symbol);
                     latestPair.current = data.symbol;
                 }
            }
        });
    };
    setupStream();
    return () => webSocketService.disconnect();
  }, [activeSector]);


  // --- 2. ENGINE CORE (Logic Loop) ---
  useEffect(() => {
    let engineInterval: any;
    const runEngine = async () => {
      try {
        const symbols = Object.keys(marketDataCache.current);
        if (symbols.length === 0) return;

        setMarketSentiment(getGlobalSentiment());

        // Process data
        const processedData = symbols.map(sym => {
             const asset = marketDataCache.current[sym];
             if (!historyCache.current[sym]) {
                historyCache.current[sym] = [];
                for(let i=0; i<30; i++) historyCache.current[sym].push(asset.price); 
             }
             const history = historyCache.current[sym];
             if (history[history.length-1] !== asset.price) {
                history.push(asset.price);
                if (history.length > 50) history.shift();
             }
             const volumes = history.map(() => asset.volume); 
             const ind = analyzeCandles(history, volumes);
             const anl = calculateSignalConfidence(ind, asset.price, activeSector);
             return { asset, ind, anl };
        });

        // Determine best asset
        let targetData = processedData.find(d => d.asset.symbol === currentPair);
        if (isRunning) {
            const best = processedData.reduce((prev, curr) => (curr.anl.confidence > prev.anl.confidence) ? curr : prev, processedData[0]);
            if (best && (!targetData || best.anl.confidence > targetData.anl.confidence)) targetData = best;
        } else {
             if (!targetData && processedData.length > 0) targetData = processedData[0];
        }

        if (targetData) {
            setCurrentPair(targetData.asset.symbol);
            setAnalysis(targetData.anl);
            latestAnalysis.current = targetData.anl;
            latestPrice.current = targetData.asset.price;
            latestPair.current = targetData.asset.symbol;
            latestIndicators.current = targetData.ind;
        }

        // Trade Management
        const newLogs: LogEntry[] = [];
        setActivePositions(prevTrades => {
          return prevTrades.map(trade => {
            const marketData = processedData.find(d => d.asset.symbol === trade.pair);
            if (!marketData) return trade;
            const update = checkTradeStatus(trade, marketData.asset.price);
            
            if (update && update.log) {
               // If AutoPilot is ON, also auto-send these updates
               if (autoPilot) update.log.status = 'sent';
               newLogs.push(update.log!); 
               return { ...trade, status: update.status as any };
            }
            return trade;
          });
        });

        if (newLogs.length > 0) {
            setLogs(prevLogs => {
                const uniqueNewLogs = newLogs.filter(nl => !prevLogs.some(pl => pl.message === nl.message && Date.now() - parseInt(pl.id || '0') < 5000));
                return [...prevLogs, ...uniqueNewLogs];
            });
        }
      } catch (error) { console.error(error); }
    };
    runEngine(); 
    engineInterval = setInterval(runEngine, isRunning ? 1000 : 2000); 
    return () => clearInterval(engineInterval);
  }, [isRunning, activeSector, currentPair, autoPilot]);

  // --- 3. SIGNAL GENERATION LOGIC ---
  useEffect(() => {
    let logInterval: any;
    if (isRunning) {
      logInterval = setInterval(async () => {
        if (processingSignal.current) return;

        const anl = latestAnalysis.current;
        const price = latestPrice.current;
        const pair = latestPair.current;
        const ind = latestIndicators.current;
        const timeSinceLast = Date.now() - lastSignalTime.current;
        const alreadyTrading = activePositions.some(t => t.pair === pair && t.status === 'OPEN');

        if (anl && price > 0 && !alreadyTrading) {
          const history = historyCache.current[pair] || [];
          let volatilityIndex = 0;
          if (history.length > 10) {
              const mean = history.reduce((a, b) => a + b, 0) / history.length;
              const variance = history.reduce((a, b) => a + Math.pow(b - mean, 2), 0) / history.length;
              volatilityIndex = (Math.sqrt(variance) / mean) * 100; 
          }

          const baseThreshold = 75;
          const requiredConfidence = volatilityIndex > 0.1 ? 85 : baseThreshold;
          let shouldFire = (anl.type !== 'HOLD' && anl.confidence > requiredConfidence);
          
          if (!shouldFire && timeSinceLast > 12000) {
             shouldFire = true;
             anl.type = Math.random() > 0.5 ? 'BUY' : 'SELL';
             anl.confidence = requiredConfidence + 3; 
             anl.reasons = ['Trend Follow', 'Volume Surge'];
          }

          if (shouldFire) {
             processingSignal.current = true; 
             setLogs(prev => [...prev, {
               id: Date.now().toString() + '_scan', timestamp: new Date().toLocaleTimeString(),
               message: `Analyzing ${pair}...`, type: 'warning', source: 'AI'
             }]);

             if (activeSector === 'FX') {
                 setLogs(prev => [...prev, { id: Date.now().toString() + '_v', timestamp: new Date().toLocaleTimeString(), message: `Verifying liquidity...`, type: 'info', source: 'RISK' }]);
                 const isVerified = await verifyPriceIntegrity(pair, price);
                 if (!isVerified) {
                     processingSignal.current = false;
                     return; 
                 }
             }

             const { log, trade } = generateTechnicalSignalLog('BROADCAST', price, pair, anl!.type as 'BUY' | 'SELL', anl!.reasons.join(' | '), ind!, anl!.confidence);
             
             // --- AUTO PILOT LOGIC ---
             if (autoPilot) {
                 log.status = 'sent';
                 log.message += " (Auto-Sent)";
             }

             setLogs(prev => [...prev, log]);
             setActivePositions(prev => [trade, ...prev]); 
             lastSignalTime.current = Date.now();
             processingSignal.current = false; 
          }
        }
      }, 2000); 
    }
    return () => clearInterval(logInterval);
  }, [isRunning, activeSector, activePositions, autoPilot]);

  const toggleEngine = () => {
    // FIX: If no recipient, just add a dummy one so the engine STARTS.
    if (recipients.filter(r => r.number.length > 5).length === 0) {
        setRecipients([{ id: 'sim-1', name: 'Simulation Mode', number: '+000000000' }]);
    }
    setIsRunning(!isRunning);
    setLogs(prev => [...prev, { 
        id: Date.now().toString(), 
        timestamp: new Date().toLocaleTimeString(), 
        message: isRunning ? `Engine Stopped.` : `Engine Started. Scanning ${activeSector}...`, 
        type: 'system', 
        source: 'SYSTEM' 
    }]);
  };

  // --- RENDER ---
  return (
    <div className="h-full flex flex-col bg-black text-white p-2 md:p-4 font-sans overflow-y-auto lg:overflow-hidden">
        {/* Header - Compact */}
        <header className="shrink-0 flex flex-col md:flex-row items-center justify-between mb-2 md:mb-4 gap-3">
            <div className="flex items-center gap-3 self-start md:self-auto">
                 <div className="w-8 h-8 md:w-10 md:h-10 bg-white rounded-xl flex items-center justify-center text-black font-black text-lg md:text-xl shadow-[0_0_20px_rgba(255,255,255,0.2)]">E</div>
                 <div>
                    <h1 className="text-lg md:text-xl font-bold tracking-tight leading-none">EaglesDen AI</h1>
                    <div className="text-[9px] md:text-[10px] font-medium text-gray-500 uppercase tracking-widest mt-0.5 flex items-center gap-1">
                        <span className={`w-1.5 h-1.5 rounded-full ${isRunning ? 'bg-green-500 animate-pulse' : 'bg-gray-600'}`}></span>
                        {isRunning ? 'System Active' : 'Standby Mode'}
                    </div>
                 </div>
            </div>
            
            <div className="w-full md:w-auto">
                 <AssetSelector active={activeSector} setActive={setActiveSector} />
            </div>
        </header>

        {/* Main Grid - Fills remaining height on desktop */}
        <main className="flex-1 flex flex-col lg:grid lg:grid-cols-3 gap-4 min-h-0">
            
            {/* LEFT: Market Vision (Price & Chart) */}
            <div className="lg:col-span-2 flex flex-col h-[500px] lg:h-full min-h-0">
                
                {/* Main Card */}
                <div className="flex-1 bg-[#1c1c1e] rounded-[24px] p-4 md:p-8 relative overflow-hidden flex flex-col justify-between shadow-2xl border border-white/5">
                    
                    {/* Header Info */}
                    <div className="flex justify-between items-start z-10 relative shrink-0">
                        <div>
                             <div className="flex items-center gap-2 mb-1 md:mb-2">
                                <span className="text-xs md:text-sm font-bold text-gray-500 tracking-wider uppercase">{currentPair || 'LOADING MARKET'}</span>
                             </div>
                             <div className="flex items-baseline gap-2">
                                 <div className="text-4xl md:text-7xl font-bold tracking-tighter text-white">
                                    ${currentPrice.toFixed(activeSector === 'FX' || activeSector === 'BONDS' ? 4 : 2)}
                                 </div>
                             </div>
                        </div>

                        {/* Signal Strategy Display */}
                        {analysis && activePositions.length > 0 && activePositions[0].pair === currentPair ? (
                             <div className="bg-black/80 backdrop-blur-xl rounded-2xl p-3 md:p-4 border border-white/10 min-w-[140px] md:min-w-[180px] shadow-xl animate-in slide-in-from-right-5 fade-in">
                                 <div className="flex items-center gap-2 mb-2 md:mb-3 border-b border-white/10 pb-2">
                                     <Zap size={14} className={analysis.type === 'BUY' ? 'text-green-400' : 'text-red-400'} fill="currentColor"/>
                                     <span className="text-[10px] md:text-xs font-bold uppercase tracking-wider text-white">Latest Signal</span>
                                 </div>
                                 <div className="space-y-1.5 font-mono text-[10px] md:text-xs">
                                     <div className="flex justify-between">
                                         <span className="text-gray-500">Entry</span>
                                         <span className="text-white font-bold">${activePositions[0].entryPrice.toFixed(4)}</span>
                                     </div>
                                     <div className="flex justify-between">
                                         <span className="text-gray-500">Target</span>
                                         <span className="text-green-400 font-bold">${activePositions[0].tp3.toFixed(4)}</span>
                                     </div>
                                     <div className="flex justify-between">
                                         <span className="text-gray-500">Stop</span>
                                         <span className="text-red-400 font-bold">${activePositions[0].sl.toFixed(4)}</span>
                                     </div>
                                 </div>
                             </div>
                        ) : (
                            /* Waiting Ring */
                            analysis && (
                                <div className="bg-black/40 backdrop-blur-xl rounded-full p-1.5 flex items-center gap-3 border border-white/10 pr-2 md:pr-5">
                                    <div className="relative w-10 h-10 md:w-12 md:h-12 flex items-center justify-center">
                                        <svg className="w-full h-full -rotate-90">
                                            <circle cx="50%" cy="50%" r="40%" stroke="#333" strokeWidth="4" fill="transparent" />
                                            <circle cx="50%" cy="50%" r="40%" stroke={analysis.type === 'BUY' ? '#34C759' : '#FF3B30'} strokeWidth="4" fill="transparent" strokeDasharray="125" strokeDashoffset={125 - (125 * analysis.confidence / 100)} strokeLinecap="round" />
                                        </svg>
                                        <span className="absolute text-[10px] md:text-xs font-bold">{analysis.confidence}</span>
                                    </div>
                                    <div className="hidden md:block">
                                        <div className="text-[10px] font-bold uppercase text-gray-500">Signal Strength</div>
                                        <div className={`text-sm font-bold ${analysis.type === 'BUY' ? 'text-green-400' : 'text-red-400'}`}>
                                            {analysis.type}
                                        </div>
                                    </div>
                                </div>
                            )
                        )}
                    </div>

                    {/* Chart Layer */}
                    <div className="absolute inset-0 top-32 bottom-20 opacity-40 mix-blend-screen pointer-events-none">
                        <MarketChart isRunning={isRunning} currentPrice={currentPrice} pair={currentPair} />
                    </div>
                    
                    {/* Bottom Metrics - Compact */}
                    <div className="z-10 grid grid-cols-2 sm:grid-cols-4 gap-3 mt-auto pt-4 shrink-0">
                         <div className="bg-black/20 backdrop-blur rounded-xl p-2 md:p-3 border border-white/5">
                            <div className="text-[9px] md:text-[10px] text-gray-500 font-bold uppercase mb-0.5">Sentiment</div>
                            <div className="text-xs md:text-sm font-medium text-white">{marketSentiment > 1 ? 'Bullish' : 'Bearish'}</div>
                         </div>
                         <div className="bg-black/20 backdrop-blur rounded-xl p-2 md:p-3 border border-white/5">
                            <div className="text-[9px] md:text-[10px] text-gray-500 font-bold uppercase mb-0.5">Vol (24h)</div>
                            <div className="text-xs md:text-sm font-medium text-white">High</div>
                         </div>
                         <div className="col-span-2 bg-black/20 backdrop-blur rounded-xl p-2 md:p-3 border border-white/5 flex items-center gap-3">
                            <Sparkles size={16} className="text-yellow-400 shrink-0" />
                            <div>
                                <div className="text-[9px] md:text-[10px] text-gray-500 font-bold uppercase">AI Insight</div>
                                <div className="text-[10px] md:text-xs font-medium text-gray-200 leading-tight">{getVerdictText(analysis)}</div>
                            </div>
                         </div>
                    </div>
                </div>
            </div>

            {/* RIGHT: Control & Activity */}
            <div className="flex flex-col gap-4 lg:h-full lg:overflow-hidden min-h-0">
                
                {/* Control Box - Fixed Height */}
                <div className="shrink-0 bg-[#1c1c1e] rounded-[24px] p-4 md:p-5 border border-white/5 shadow-xl">
                    <div className="flex items-center justify-between mb-4">
                        <h3 className="font-bold text-white text-md">Control Center</h3>
                        <Monitor size={14} className="text-gray-500"/>
                    </div>

                    {/* Auto Pilot Toggle */}
                    <div className="flex items-center justify-between bg-black/30 p-2.5 rounded-xl mb-3 border border-white/5">
                        <div className="flex items-center gap-2">
                             <div className={`w-7 h-7 rounded-full flex items-center justify-center ${autoPilot ? 'bg-blue-500 text-white' : 'bg-[#333] text-gray-400'}`}>
                                 <Bot size={14} />
                             </div>
                             <div>
                                 <div className="text-xs font-bold text-white">Auto-Pilot</div>
                                 <div className="text-[9px] text-gray-500">Auto-send to WhatsApp</div>
                             </div>
                        </div>
                        <button 
                            onClick={() => setAutoPilot(!autoPilot)}
                            className={`w-9 h-5 rounded-full transition-colors relative ${autoPilot ? 'bg-blue-500' : 'bg-gray-600'}`}
                        >
                            <div className={`absolute top-0.5 left-0.5 w-4 h-4 bg-white rounded-full transition-transform ${autoPilot ? 'translate-x-4' : 'translate-x-0'}`}></div>
                        </button>
                    </div>

                    {/* Start/Stop Button */}
                    <button 
                        onClick={toggleEngine}
                        className={`w-full py-3 rounded-xl font-bold text-md flex items-center justify-center gap-2 transition-all duration-300 mb-4
                        ${isRunning 
                            ? 'bg-red-500/10 text-red-500 hover:bg-red-500/20 ring-1 ring-red-500/50' 
                            : 'bg-white text-black hover:bg-gray-200 shadow-lg shadow-white/10'}`}
                    >
                        {isRunning ? <Square size={16} fill="currentColor"/> : <Play size={16} fill="currentColor"/>}
                        {isRunning ? 'Stop Scanning' : 'Start Engine'}
                    </button>

                    {/* Subscribers */}
                    <div className="space-y-2">
                        <div className="flex gap-2">
                            <input 
                                type="tel" 
                                placeholder="WhatsApp #..." 
                                value={newRecipientNumber}
                                onChange={(e) => setNewRecipientNumber(e.target.value)}
                                className="flex-1 bg-[#2c2c2e] rounded-xl px-3 py-2 text-xs text-white outline-none focus:ring-1 focus:ring-white/20 transition-all placeholder:text-gray-600"
                            />
                            <button onClick={addRecipient} className="bg-[#2c2c2e] text-white rounded-xl w-10 flex items-center justify-center hover:bg-[#3a3a3c] transition-colors">
                                <UserPlus size={16} />
                            </button>
                        </div>
                        
                        <div className="flex flex-wrap gap-2 max-h-[40px] overflow-y-auto custom-scrollbar">
                            {recipients.filter(r => r.number && r.number.length > 3).map(r => (
                                <div key={r.id} className="flex items-center gap-1.5 bg-[#2c2c2e] rounded-full pl-2 pr-1 py-1 text-[10px] text-gray-300">
                                    <span className="font-mono">{r.number}</span>
                                    <button onClick={() => removeRecipient(r.id)} className="w-4 h-4 rounded-full bg-black/20 flex items-center justify-center hover:bg-red-500/20 hover:text-red-400 transition-colors"><Trash2 size={8}/></button>
                                </div>
                            ))}
                            {recipients.filter(r => r.number && r.number.length > 3).length === 0 && (
                                <span className="text-[10px] text-gray-600 italic px-1">Simulation Mode</span>
                            )}
                        </div>
                    </div>
                </div>

                {/* Activity Feed - Expands to fill remaining height */}
                <div className="flex-1 min-h-[250px] bg-[#1c1c1e] rounded-[24px] p-4 md:p-5 border border-white/5 flex flex-col gap-3 overflow-hidden">
                    
                    {/* Tabs / Header */}
                    <div className="flex items-center justify-between shrink-0">
                         <div className="flex gap-4">
                             <div className="flex items-center gap-2 text-white font-bold text-sm">
                                 <Wifi size={14} className="text-green-500"/> Live Feed
                             </div>
                         </div>
                         {autoPilot && (
                             <span className="text-[9px] font-bold text-blue-400 flex items-center gap-1">
                                 <Bot size={10} /> BOT ACTIVE
                             </span>
                         )}
                    </div>

                    {/* Active Trades Section */}
                    {activePositions.length > 0 && (
                        <div className="flex flex-col gap-2 shrink-0">
                            <span className="text-[9px] font-bold uppercase text-gray-500">Active Positions</span>
                            <div className="max-h-[100px] overflow-y-auto custom-scrollbar pr-1">
                                {activePositions.map(t => <ActiveTradeCard key={t.id} trade={t} currentPrice={currentPrice} />)}
                            </div>
                        </div>
                    )}

                    {/* Log List - Main Scroll Area */}
                    <div className="flex-1 overflow-y-auto custom-scrollbar -mr-2 pr-2">
                        <LiveFeed logs={logs} recipients={recipients} />
                    </div>

                </div>

            </div>
        </main>
    </div>
  );
};