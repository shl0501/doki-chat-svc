import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { fetchCharacterJourney } from "../api/journey";
import type { CharacterId, CharacterJourneyDto } from "../types/api";

type JourneyResource = {
  data: CharacterJourneyDto | null;
  loading: boolean;
  error: string | null;
};

type ProgressContextValue = {
  journeyFor: (characterId: CharacterId) => JourneyResource;
  loadJourney: (characterId: CharacterId) => Promise<CharacterJourneyDto | null>;
};

const EMPTY_RESOURCE: JourneyResource = {
  data: null,
  loading: false,
  error: null,
};

const ProgressContext = createContext<ProgressContextValue | null>(null);

export function ProgressProvider({ children }: { children: ReactNode }) {
  const [journeys, setJourneys] = useState<
    Partial<Record<CharacterId, JourneyResource>>
  >({});

  const loadJourney = useCallback(async (characterId: CharacterId) => {
    setJourneys((current) => ({
      ...current,
      [characterId]: {
        data: current[characterId]?.data ?? null,
        loading: true,
        error: null,
      },
    }));
    try {
      const data = await fetchCharacterJourney(characterId);
      setJourneys((current) => ({
        ...current,
        [characterId]: { data, loading: false, error: null },
      }));
      return data;
    } catch (error) {
      setJourneys((current) => ({
        ...current,
        [characterId]: {
          data: current[characterId]?.data ?? null,
          loading: false,
          error: error instanceof Error ? error.message : String(error),
        },
      }));
      return null;
    }
  }, []);

  const journeyFor = useCallback(
    (characterId: CharacterId) => journeys[characterId] ?? EMPTY_RESOURCE,
    [journeys],
  );

  const value = useMemo(
    () => ({ journeyFor, loadJourney }),
    [journeyFor, loadJourney],
  );

  return (
    <ProgressContext.Provider value={value}>{children}</ProgressContext.Provider>
  );
}

export function useProgress() {
  const context = useContext(ProgressContext);
  if (!context) throw new Error("ProgressProvider missing");
  return context;
}
