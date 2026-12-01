import { lazy, Suspense } from 'react';
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import { ThemeProvider } from './context/ThemeContext';
import { AuthProvider } from './context/AuthContext';
import { useAuth } from './context/useAuth';
import Login from './pages/Login';
import { Layout } from './components/Layout';
import { AccessBoundary, RequireSection } from './components/AccessBoundary';
import { AccessAdmin } from './pages/AccessAdmin';
import { Home } from './pages/Home';
import { Intelligence } from './pages/Intelligence';
import { DemandForecasting } from './pages/DemandForecasting';
import { ActionableInsights } from './pages/ActionableInsights';
import { AiCopilot } from './pages/AiCopilot';
import { AiControlPanel } from './pages/AiControlPanel';
import { AiControlDecisions, AiControlEpisodeDetail, AiControlSignalDetail, AiControlToday } from './pages/AiControlToday';
import { AiControlBusinessRules } from './pages/AiControlBusinessRules';
import { AiControlNotifications } from './pages/AiControlNotifications';
import { AiControlGuide } from './pages/AiControlGuide';
import { DataEngineering } from './pages/DataEngineering';
import { DataImportGuide } from './pages/DataImportGuide';
import { PowerBiMock } from './pages/PowerBiMock';
import { Libreria } from './pages/Libreria';
import { Marginality } from './pages/Marginality';
import { MarginEntity } from './pages/MarginEntity';
import { Sales } from './pages/Sales';

const AgentOffice = lazy(() => import('./pages/AgentOffice').then(module => ({ default: module.AgentOffice })));
const OfficeDemo = import.meta.env.DEV ? lazy(() => import('./pages/OfficeDemo')) : null;

const ProtectedRoute = ({ children }: { children: React.ReactNode }) => {
  const { isAuthenticated } = useAuth();
  if (!isAuthenticated) {
    return <Navigate to="/login" replace />;
  }
  return <>{children}</>;
};

function App() {
  return (
    <ThemeProvider>
      <AuthProvider>
        <BrowserRouter>
          <Routes>
          <Route path="/login" element={<Login />} />
          {OfficeDemo && <Route path="/oficina-demo" element={<Suspense fallback={<div className="p-8">Cargando oficina…</div>}><OfficeDemo /></Suspense>} />}
          <Route path="/" element={<ProtectedRoute><AccessBoundary><Layout /></AccessBoundary></ProtectedRoute>}>
            <Route index element={<RequireSection section="dashboard"><Home /></RequireSection>} />
            <Route path="sales" element={<RequireSection section="sales"><Sales /></RequireSection>} />
            <Route path="inventory" element={<RequireSection section="inventory"><Intelligence /></RequireSection>} />
            <Route path="forecast" element={<RequireSection section="forecast"><DemandForecasting /></RequireSection>} />
            <Route path="alerts" element={<RequireSection section="ai-control"><ActionableInsights /></RequireSection>} />
            <Route path="copilot" element={<RequireSection section="copilot"><AiCopilot /></RequireSection>} />
            <Route path="ai-control" element={<RequireSection section="ai-control"><AiControlToday /></RequireSection>} />
            <Route path="ai-control/analistas" element={<RequireSection section="ai-control"><AiControlPanel /></RequireSection>} />
            <Route path="ai-control/oficina" element={<RequireSection section="ai-control"><Suspense fallback={<div className="p-8">Cargando oficina…</div>}><AgentOffice /></Suspense></RequireSection>} />
            <Route path="ai-control/senal/:id" element={<RequireSection section="ai-control"><AiControlSignalDetail /></RequireSection>} />
            <Route path="ai-control/episodio/:id" element={<RequireSection section="ai-control"><AiControlEpisodeDetail /></RequireSection>} />
            <Route path="ai-control/decisiones" element={<RequireSection section="ai-control"><AiControlDecisions /></RequireSection>} />
            <Route path="ai-control/reglas" element={<RequireSection section="ai-control"><AiControlBusinessRules /></RequireSection>} />
            <Route path="ai-control/avisos" element={<RequireSection section="admin"><AiControlNotifications /></RequireSection>} />
            <Route path="ai-control/guia" element={<RequireSection section="ai-control"><AiControlGuide /></RequireSection>} />
            <Route path="marginalidad" element={<RequireSection section="marginalidad"><Marginality /></RequireSection>} />
            <Route path="marginalidad/:tipo/:id" element={<RequireSection section="marginalidad"><MarginEntity /></RequireSection>} />
            <Route path="integrations" element={<RequireSection section="integrations"><DataEngineering /></RequireSection>} />
            <Route path="import-guide" element={<RequireSection section="import-guide"><DataImportGuide /></RequireSection>} />
            <Route path="powerbi" element={<RequireSection section="powerbi"><PowerBiMock /></RequireSection>} />
            <Route path="libreria" element={<RequireSection section="libreria"><Libreria /></RequireSection>} />
            <Route path="access-admin" element={<RequireSection section="admin"><AccessAdmin /></RequireSection>} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Route>
        </Routes>
      </BrowserRouter>
    </AuthProvider>
    </ThemeProvider>
  );
}

export default App;
