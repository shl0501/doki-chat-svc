import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { CharacterSelectPage } from "./pages/CharacterSelectPage";
import { ChapterSelectPage } from "./pages/ChapterSelectPage";
import { ChatPage } from "./pages/ChatPage";
import { CatalogProvider } from "./state/CatalogContext";
import { ProgressProvider } from "./state/ProgressContext";
import "./index.css";

export default function App() {
  return (
    <CatalogProvider>
      <ProgressProvider>
        <BrowserRouter>
          <Routes>
            <Route path="/" element={<CharacterSelectPage />} />
            <Route
              path="/characters/:characterId/chapters"
              element={<ChapterSelectPage />}
            />
            <Route
              path="/characters/:characterId/chapters/:chapterId/chat"
              element={<ChatPage />}
            />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </BrowserRouter>
      </ProgressProvider>
    </CatalogProvider>
  );
}
