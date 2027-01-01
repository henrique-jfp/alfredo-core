import React, { Suspense, lazy, useEffect, useState } from 'react';
import { Sidebar, TabId } from './components/Sidebar';
import { Topbar } from './components/Topbar';
import { OverviewTab } from './components/tabs/OverviewTab';
import { WebMic } from './components/WebMic';
import { AmbientBackground } from './components/AmbientBackground';
import { ToastProvider } from './components/Toast';
import { SkeletonKpiGrid } from './components/ui/DashboardPrimitives';
import { api } from './lib/api';

const SatellitesTab = lazy(() => import('./components/tabs/SatellitesTab').then((m) => ({ default: m.SatellitesTab })));
const IntelligenceTab = lazy(() => import('./components/tabs/IntelligenceTab').then((m) => ({ default: m.IntelligenceTab })));
const RoutinesTab = lazy(() => import('./components/tabs/RoutinesTab').then((m) => ({ default: m.RoutinesTab })));
const DreamsTab = lazy(() => import('./components/tabs/DreamsTab').then((m) => ({ default: m.DreamsTab })));
const SettingsTab = lazy(() => import('./components/tabs/SettingsTab').then((m) => ({ default: m.SettingsTab })));
const ResidentsTab = lazy(() => import('./components/tabs/ResidentsTab').then((m) => ({ default: m.ResidentsTab })));
const IntegrationsTab = lazy(() => import('./components/tabs/IntegrationsTab').then((m) => ({ default: m.IntegrationsTab })));
const DevicesTab = lazy(() => import('./components/tabs/DevicesTab').then((m) => ({ default: m.DevicesTab })));
const CalendarTab = lazy(() => import('./components/tabs/CalendarTab').then((m) => ({ default: m.CalendarTab })));
const WeatherTab = lazy(() => import('./components/tabs/WeatherTab').then((m) => ({ default: m.WeatherTab })));
const LibraryTab = lazy(() => import('./components/tabs/LibraryTab').then((m) => ({ default: m.LibraryTab })));
const VirtualKeyboard = lazy(() => import('./components/VirtualKeyboard').then((m) => ({ default: m.VirtualKeyboard })));

function applyDashboardTheme(theme?: string | null) {
  const normalized = (theme || 'brass').toLowerCase();
  const valid = normalized === 'sapphire' || normalized === 'ruby' ? normalized : 'brass';
  document.documentElement.setAttribute('data-theme', valid);
  try {
    localStorage.setItem('alfredo_theme', valid);
  } catch {
    // ignore storage errors
  }
}

export default function App() {
  const [activeTab, setActiveTab] = React.useState<TabId>('visao-geral');
  const [isServerMode, setIsServerMode] = useState(false);
  const [keyboardHeight, setKeyboardHeight] = useState(0);

  useEffect(() => {
    // Aplica tema salvo imediatamente (zero flicker) e sincroniza com o servidor
    applyDashboardTheme(localStorage.getItem('alfredo_theme'));
    api.getSettings()
      .then((s) => {
        if (s && s.dashboard_theme) {
          applyDashboardTheme(s.dashboard_theme);
        }
      })
      .catch(() => {
        // mantém tema local se offline
      });

    // Check if mode is forced via URL or localStorage
    const params = new URLSearchParams(window.location.search);
    const urlMode = params.get('mode');
    
    if (urlMode === 'server') {
      setIsServerMode(true);
      localStorage.setItem('mode', 'server');
    } else if (urlMode === 'desktop' || urlMode === 'mobile') {
      setIsServerMode(false);
      localStorage.setItem('mode', urlMode);
    } else {
      const storedMode = localStorage.getItem('mode');
      if (storedMode === 'server') {
        setIsServerMode(true);
      }
    }
  }, []);

  const getTabTitle = (tab: TabId) => {
    switch (tab) {
      case 'visao-geral': return { title: 'Visão Geral', sub: 'Centro de controle da sua casa inteligente.' };
      case 'dispositivos': return { title: 'Ambientes', sub: 'Controle manual de aparelhos, luzes e sensores.' };
      case 'integracoes': return { title: 'Integrações', sub: 'Conecte serviços externos para expandir os poderes.' };
      case 'rotinas': return { title: 'Rotinas Automáticas', sub: 'Ensine o Alfredo a ter iniciativa própria.' };
      case 'satelites': return { title: 'Controle de Frota', sub: 'Gerencie os satélites espalhados pela casa.' };
      case 'inteligencia': return { title: 'Inteligência', sub: 'Controle o Cérebro, as APIs e a Memória.' };
      case 'sonhos': return { title: 'Diário de Sonhos', sub: 'Exploração psicanalítica do seu subconsciente.' };
      case 'calendario': return { title: 'Calendário', sub: 'Compromissos, eventos e lembretes da agenda.' };
      case 'clima': return { title: 'Clima', sub: 'Condições atuais e previsão do tempo para sua região.' };
      case 'biblioteca': return { title: 'Biblioteca', sub: 'Livros e leitura interativa' };
      case 'moradores': return { title: 'Moradores & WhatsApp', sub: 'Instância exclusiva do Alfredo e permissões por morador.' };
      case 'configuracoes': return { title: 'Configurações', sub: 'Ajuste parâmetros globais, endereços e chaves.' };
    }
  };

  const currentHeaders = getTabTitle(activeTab);

  const renderTab = () => {
    switch (activeTab) {
      case 'visao-geral': return <OverviewTab />;
      case 'dispositivos': return <DevicesTab />;
      case 'integracoes': return <IntegrationsTab />;
      case 'rotinas': return <RoutinesTab />;
      case 'satelites': return <SatellitesTab />;
      case 'inteligencia': return <IntelligenceTab />;
      case 'sonhos': return <DreamsTab />;
      case 'calendario': return <CalendarTab />;
      case 'clima': return <WeatherTab />;
      case 'biblioteca': return <LibraryTab />;
      case 'moradores': return <ResidentsTab />;
      case 'configuracoes': return <SettingsTab />;
    }
  };

  return (
    <ToastProvider>
      <AmbientBackground />
      <div className="grain-overlay" />
      <div className="flex h-[100dvh] w-full flex-col overflow-hidden bg-[color:var(--bg-base)] text-[color:var(--text-primary)] selection:bg-[rgba(212,162,78,0.28)] md:flex-row">
        {isServerMode && (
          <Suspense fallback={null}>
            <VirtualKeyboard onHeightChange={setKeyboardHeight} />
          </Suspense>
        )}
        <WebMic />
        <Sidebar activeTab={activeTab} onTabChange={setActiveTab} />
        
        <main 
          className="pt-safe-main relative z-10 flex min-w-0 flex-1 flex-col px-4 transition-all duration-300 ease-out md:px-8"
          style={{
            paddingBottom: keyboardHeight > 0 ? `${keyboardHeight}px` : undefined,
            height: '100dvh'
          }}
        >
          {activeTab !== 'visao-geral' && <Topbar title={currentHeaders.title} subtitle={currentHeaders.sub} />}
          
          <div className="relative min-h-0 flex-1 overflow-hidden">
            <div className="h-full overflow-x-hidden overflow-y-auto pb-28 md:pb-6">
              <Suspense
                fallback={
                  <div className="space-y-4 py-2">
                    <SkeletonKpiGrid count={4} />
                  </div>
                }
              >
                <div key={activeTab} className="fade-up">
                  {renderTab()}
                </div>
              </Suspense>
            </div>
          </div>
        </main>
      </div>
    </ToastProvider>
  );
}
