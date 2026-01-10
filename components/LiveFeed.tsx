import React, { useState, useEffect } from 'react';
import { Send, CheckCircle2, AlertTriangle, Info, DollarSign } from 'lucide-react';

export interface LogEntry {
  id: string;
  timestamp: string;
  message: string;
  rawMessage?: string; 
  type: 'info' | 'success' | 'warning' | 'error' | 'system' | 'profit';
  source: string;
  status?: 'idle' | 'sending' | 'sent' | 'failed';
}

export interface Recipient {
  id: string;
  name: string;
  number: string;
}

interface Props {
  logs: LogEntry[];
  recipients?: Recipient[];
}

export const LiveFeed: React.FC<Props> = ({ logs, recipients }) => {
  // Local state to handle manual broadcasts that haven't been "auto-sent"
  const [manualStatus, setManualStatus] = useState<Record<string, string>>({});

  const handleBroadcast = (log: LogEntry) => {
    const target = recipients?.find(r => r.number && r.number.length > 5);
    if (!target || !log.rawMessage) return alert("Please add a valid subscriber first.");

    const cleanNum = target.number.replace(/[^0-9]/g, '');
    try {
        const text = encodeURIComponent(log.rawMessage);
        window.open(`https://wa.me/${cleanNum}?text=${text}`, '_blank');
        setManualStatus(prev => ({ ...prev, [log.id]: 'sent' }));
    } catch (e) {
        setManualStatus(prev => ({ ...prev, [log.id]: 'error' }));
    }
  };

  return (
    <div className="flex flex-col-reverse gap-3 pb-2">
      {logs.map((log) => {
        // Determine status from either Auto-Pilot (log.status) or Manual action (manualStatus)
        const effectiveStatus = log.status || manualStatus[log.id] || 'idle';
        const isActionable = (log.type === 'success' || log.type === 'profit');
        
        return (
            <div key={log.id} className="group flex gap-3 text-sm animate-in fade-in slide-in-from-bottom-2 bg-white/5 p-3 rounded-xl border border-white/5">
               <div className="mt-0.5 shrink-0 opacity-90">
                  {getIcon(log.type)}
               </div>
               <div className="flex-1 min-w-0">
                   <div className="flex justify-between items-start">
                       <p className={`leading-relaxed font-medium ${log.type === 'system' ? 'text-gray-500 italic' : 'text-gray-200'}`}>
                          {log.message}
                       </p>
                       <span className="text-[10px] text-gray-500 font-mono ml-3 whitespace-nowrap mt-0.5">{log.timestamp}</span>
                   </div>
                   
                   {/* Action Bar */}
                   {isActionable && (
                       <div className="mt-2 flex items-center justify-between">
                           <div className="flex gap-2">
                               {effectiveStatus === 'sent' ? (
                                   <span className="text-[10px] bg-green-500/20 text-green-400 px-2 py-0.5 rounded flex items-center gap-1 font-bold">
                                       <CheckCircle2 size={10} /> SENT TO WHATSAPP
                                   </span>
                               ) : (
                                   <span className="text-[10px] bg-gray-700/50 text-gray-400 px-2 py-0.5 rounded flex items-center gap-1">
                                       WAITING FOR BROADCAST...
                                   </span>
                               )}
                           </div>
                           
                           {effectiveStatus !== 'sent' && (
                               <button 
                                   onClick={() => handleBroadcast(log)}
                                   className="text-[10px] bg-white text-black hover:bg-gray-200 px-3 py-1 rounded-lg flex items-center gap-1.5 font-bold transition-colors"
                               >
                                   BROADCAST <Send size={10} />
                               </button>
                           )}
                       </div>
                   )}
               </div>
            </div>
        );
      })}
    </div>
  );
};

function getIcon(type: string) {
  switch (type) {
    case 'success': return <CheckCircle2 size={18} className="text-green-500"/>;
    case 'profit': return <DollarSign size={18} className="text-yellow-400"/>;
    case 'warning': return <AlertTriangle size={18} className="text-orange-500"/>;
    case 'error': return <AlertTriangle size={18} className="text-red-500"/>;
    case 'system': return <Info size={18} className="text-blue-400"/>;
    default: return <Info size={18} className="text-gray-600"/>;
  }
}