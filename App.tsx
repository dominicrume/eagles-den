import React from 'react';
import { Dashboard } from './components/Dashboard';

const App: React.FC = () => {
  return (
    <div className="flex h-screen w-full bg-afi-bg text-white overflow-hidden font-sans selection:bg-afi-accent selection:text-black">
      <Dashboard />
    </div>
  );
};

export default App;