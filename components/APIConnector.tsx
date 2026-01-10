import React, { useState } from 'react';
import { ShieldCheck, CheckCircle2, MessageCircle, Phone, Globe } from 'lucide-react';

interface Props {
  onConnect: () => void;
  isConnected: boolean;
}

export const APIConnector: React.FC<Props> = ({ onConnect, isConnected }) => {
  const [config, setConfig] = useState({
    senderNum: '',
    ukNum: '',
    ngNum: '',
    bdNum: '',
    exchangeKey: ''
  });

  const handleConnect = () => {
    if (config.exchangeKey.length > 2) {
      onConnect();
    }
  };

  const handleChange = (field: string, value: string) => {
    setConfig(prev => ({ ...prev, [field]: value }));
  };

  if (isConnected) {
    return (
      <div className="bg-afi-panel border border-afi-accent/30 p-5 rounded-xl shadow-lg relative overflow-hidden">
        <div className="absolute inset-0 bg-afi-accent/5 pointer-events-none"></div>
        <div className="flex flex-col items-center justify-center py-6 text-center">
          <CheckCircle2 className="w-12 h-12 text-afi-accent mb-3" />
          <h3 className="text-white font-bold">Signal Uplink Active</h3>
          <p className="text-xs text-afi-accent mt-1 font-mono">
            ROUTING TO: UK • NG • BD
          </p>
        </div>
      </div>
    );
  }

  return (
    <div className="bg-afi-panel border border-white/10 p-5 rounded-xl shadow-lg">
      <div className="flex items-center gap-2 mb-4">
        <ShieldCheck className="w-4 h-4 text-afi-accent" />
        <h2 className="text-sm font-bold text-afi-muted uppercase tracking-widest">Configuration</h2>
      </div>

      <div className="space-y-4">
        
        {/* Sending Number */}
        <div>
          <label className="text-xs text-afi-muted mb-1 flex items-center gap-2">
            <Phone size={12} /> My Sending WhatsApp (Twilio/Bot)
          </label>
          <input 
            type="text" 
            className="w-full bg-black border border-white/10 rounded px-3 py-2 text-sm text-white focus:border-afi-accent outline-none font-mono"
            placeholder="+1 (555) 000-0000"
            value={config.senderNum}
            onChange={(e) => handleChange('senderNum', e.target.value)}
          />
        </div>

        <div className="border-t border-white/10 my-2"></div>
        <label className="text-xs text-afi-accent uppercase tracking-widest font-bold mb-2 block">Recipients</label>

        {/* UK */}
        <div>
          <label className="text-xs text-afi-muted mb-1 flex items-center gap-2">
            <Globe size={12} /> United Kingdom Number
          </label>
          <input 
            type="text" 
            className="w-full bg-black border border-white/10 rounded px-3 py-2 text-sm text-white focus:border-afi-accent outline-none font-mono"
            placeholder="+44 7700 900000"
            value={config.ukNum}
            onChange={(e) => handleChange('ukNum', e.target.value)}
          />
        </div>

        {/* Nigeria */}
        <div>
          <label className="text-xs text-afi-muted mb-1 flex items-center gap-2">
            <Globe size={12} /> Nigeria Number
          </label>
          <input 
            type="text" 
            className="w-full bg-black border border-white/10 rounded px-3 py-2 text-sm text-white focus:border-afi-accent outline-none font-mono"
            placeholder="+234 803 000 0000"
            value={config.ngNum}
            onChange={(e) => handleChange('ngNum', e.target.value)}
          />
        </div>

        {/* Bangladesh */}
        <div>
          <label className="text-xs text-afi-muted mb-1 flex items-center gap-2">
            <Globe size={12} /> Bangladesh Number
          </label>
          <input 
            type="text" 
            className="w-full bg-black border border-white/10 rounded px-3 py-2 text-sm text-white focus:border-afi-accent outline-none font-mono"
            placeholder="+880 1711 000000"
            value={config.bdNum}
            onChange={(e) => handleChange('bdNum', e.target.value)}
          />
        </div>

        <div className="border-t border-white/10 my-2"></div>

        {/* API Key */}
        <div>
          <label className="text-xs text-afi-muted mb-1 block">Exchange / MT5 Key</label>
          <div className="relative">
            <input 
              type="password" 
              className="w-full bg-black border border-white/10 rounded px-3 py-2 text-sm text-white focus:border-afi-accent outline-none font-mono"
              placeholder="API Key for Data..."
              value={config.exchangeKey}
              onChange={(e) => handleChange('exchangeKey', e.target.value)}
            />
          </div>
        </div>

        <button 
          onClick={handleConnect}
          className="w-full py-2 bg-white/5 hover:bg-white/10 border border-white/10 rounded text-xs font-bold text-white transition-colors mt-2"
        >
          ACTIVATE AI ENGINE
        </button>
      </div>
    </div>
  );
};