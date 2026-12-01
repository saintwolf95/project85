import { useEffect, useState } from 'react';
import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { useAuth } from '../context/useAuth';
import { AccessContext, useAccess } from '../context/useAccess';
import { getAccessProfile } from '../services/access';
import type { AccessProfile } from '../services/access';

export function AccessBoundary({ children }: { children: ReactNode }) {
  const { session, logout } = useAuth();
  const uid = session?.user.id;
  const [result, setResult] = useState<{ uid: string; perfil: AccessProfile | null }>();
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    if (!uid) return;
    let active = true;
    let request: AbortController | undefined;
    const refresh = () => {
      request?.abort();
      const current = new AbortController();
      request = current;
      getAccessProfile(current.signal).then(
        perfil => { if (active && !current.signal.aborted) setResult({ uid, perfil }); },
        () => { if (active && !current.signal.aborted) setResult({ uid, perfil: null }); },
      );
    };
    refresh();
    window.addEventListener('focus', refresh);
    const interval = window.setInterval(refresh, 60_000);
    return () => {
      active = false;
      request?.abort();
      window.removeEventListener('focus', refresh);
      window.clearInterval(interval);
    };
  }, [retry, uid]);

  if (!result || result.uid !== uid) return <p className="p-8" role="status">Comprobando permisos…</p>;
  if (!result.perfil) return (
    <div className="space-y-4 p-8">
      <p role="alert">No se pudo verificar tu acceso. Si es una cuenta nueva, pide al administrador que la vincule.</p>
      <button type="button" className="mr-4 underline" onClick={() => setRetry(value => value + 1)}>Volver a comprobar</button>
      <button type="button" className="underline" onClick={() => void logout()}>Cerrar sesión</button>
    </div>
  );
  return <AccessContext.Provider value={result.perfil}>{children}</AccessContext.Provider>;
}

const paths: Record<string, string> = { dashboard: '/' };

export function RequireSection({ section, children }: { section: string; children: ReactNode }) {
  const profile = useAccess();
  if (section === 'admin' ? profile.es_admin : profile.secciones.includes(section)) return <>{children}</>;
  const first = profile.secciones[0];
  return (
    <section className="space-y-3 rounded-xl border border-slate-300 p-6 dark:border-slate-700">
      <h1 className="text-xl font-semibold">Sección no disponible</h1>
      <p>Tu cuenta no tiene acceso a esta sección. El administrador puede cambiarlo en el panel de permisos.</p>
      {first && <Link className="underline" to={paths[first] ?? `/${first}`}>Ir a una sección disponible</Link>}
    </section>
  );
}
