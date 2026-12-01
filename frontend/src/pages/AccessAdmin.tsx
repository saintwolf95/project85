import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import axios from 'axios';
import { getAccessUsers, linkAccessUser, updateUserAccess } from '../services/access';
import type { AccessUser } from '../services/access';

function getError(error: unknown) {
  const detail = axios.isAxiosError(error) ? error.response?.data?.detail : null;
  return typeof detail === 'string' ? detail : 'No se pudo completar la operación. Revisa los datos e inténtalo de nuevo.';
}

const emptyIdentity = { nombre: '', email: '', uid: '' };
const input = 'mt-1 block w-full rounded-lg border border-slate-300 bg-transparent p-2 dark:border-slate-600';
const button = 'rounded-lg bg-brand-blue px-4 py-2 font-semibold text-white disabled:opacity-50';

export function AccessAdmin() {
  const [users, setUsers] = useState<AccessUser[]>([]);
  const [catalog, setCatalog] = useState<{ id: string; nombre: string }[]>([]);
  const [selected, setSelected] = useState<AccessUser | null>(null);
  const [sections, setSections] = useState<string[]>([]);
  const [identity, setIdentity] = useState(emptyIdentity);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    const request = new AbortController();
    getAccessUsers(request.signal).then(({ usuarios, catalogo }) => {
      setUsers(usuarios);
      setCatalog(catalogo);
      setLoading(false);
    }, err => {
      if (!request.signal.aborted) {
        setError(getError(err));
        setLoading(false);
      }
    });
    return () => request.abort();
  }, []);

  const select = (user: AccessUser | null) => {
    setSelected(user);
    setSections(user?.secciones ?? []);
  };
  const remember = (user: AccessUser) => {
    setUsers(previous => [...previous.filter(item => item.id !== user.id), user]
      .sort((a, b) => a.nombre.localeCompare(b.nombre, 'es')));
    select(user);
  };
  const link = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError('');
    setMessage('');
    try {
      remember(await linkAccessUser(identity));
      setIdentity(emptyIdentity);
      setMessage('Cuenta vinculada con los permisos iniciales del cliente.');
    } catch (err) {
      setError(getError(err));
    } finally {
      setBusy(false);
    }
  };
  const save = async (event: FormEvent) => {
    event.preventDefault();
    if (!selected || selected.es_admin) return;
    setBusy(true);
    setError('');
    setMessage('');
    try {
      remember(await updateUserAccess(selected.id, sections));
      setMessage('Permisos guardados.');
    } catch (err) {
      setError(getError(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <header>
        <h1 className="text-2xl font-bold">Usuarios y permisos</h1>
        <p className="mt-1 text-slate-600 dark:text-slate-300">Decide qué secciones puede usar cada cuenta de esta empresa.</p>
      </header>
      {message && <p role="status" className="text-emerald-700 dark:text-emerald-300">{message}</p>}
      {error && <p role="alert" className="text-red-700 dark:text-red-300">{error}</p>}
      {loading ? <p role="status">Cargando usuarios…</p> : catalog.length > 0 && (
        <div className="grid gap-6 lg:grid-cols-2">
          <form onSubmit={save} className="space-y-4 rounded-xl border border-slate-300 p-5 dark:border-slate-700">
            <label className="block font-semibold">Cuenta
              <select className={input} value={selected?.id ?? ''} disabled={busy} onChange={event => {
                select(users.find(user => user.id === Number(event.target.value)) ?? null);
                setError('');
                setMessage('');
              }}>
                <option value="">Selecciona un usuario</option>
                {users.map(user => <option key={user.id} value={user.id}>{user.nombre} · {user.email}</option>)}
              </select>
            </label>
            {selected && (selected.es_admin ? <p>Los administradores tienen acceso completo.</p> : (
              <>
                <fieldset disabled={busy} className="space-y-2">
                  <legend className="mb-2 font-semibold">Secciones autorizadas</legend>
                  {catalog.map(({ id, nombre }) => (
                    <label className="flex items-center gap-2" key={id}>
                      <input type="checkbox" checked={sections.includes(id)} onChange={event => {
                        const checked = event.target.checked;
                        setSections(previous => checked ? [...previous, id] : previous.filter(section => section !== id));
                      }} />
                      {nombre}
                    </label>
                  ))}
                </fieldset>
                <p className="text-sm text-slate-600 dark:text-slate-300">Activar Data Engineering también permite cargar ventas e inventario.</p>
                <button className={button} disabled={busy}>Guardar permisos</button>
              </>
            ))}
          </form>
          <form onSubmit={link} className="space-y-4 self-start rounded-xl border border-slate-300 p-5 dark:border-slate-700">
            <h2 className="text-lg font-semibold">Vincular cuenta de cliente</h2>
            <p className="text-sm text-slate-600 dark:text-slate-300">Crea primero el usuario en Supabase → Authentication → Users. Copia su UID y correo. No introduzcas aquí su contraseña.</p>
            <label className="block">Nombre
              <input className={input} required maxLength={120} value={identity.nombre} onChange={e => setIdentity({ ...identity, nombre: e.target.value })} />
            </label>
            <label className="block">Correo de acceso
              <input className={input} type="email" required maxLength={254} value={identity.email} onChange={e => setIdentity({ ...identity, email: e.target.value })} />
            </label>
            <label className="block">UID de Supabase
              <input className={input} required minLength={36} maxLength={36} value={identity.uid} onChange={e => setIdentity({ ...identity, uid: e.target.value.trim() })} />
            </label>
            <p className="text-sm text-slate-600 dark:text-slate-300">Data Engineering, Predicción Demanda y Guía de Importación quedan desactivadas inicialmente.</p>
            <button className={button} disabled={busy}>Vincular cuenta</button>
          </form>
        </div>
      )}
    </div>
  );
}
