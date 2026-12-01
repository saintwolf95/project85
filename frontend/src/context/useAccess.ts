import { createContext, useContext } from 'react';
import type { AccessProfile } from '../services/access';

export const AccessContext = createContext<AccessProfile | null>(null);

export function useAccess() {
  const profile = useContext(AccessContext);
  if (!profile) throw new Error('Falta el perfil de acceso del servidor.');
  return profile;
}
