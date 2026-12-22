import { Navigate, Route, Routes } from "react-router-dom"
import { VoicesProvider } from "@/hooks/use-voices"
import AppLayout from "@/layout/app-layout"
import ApiDocs from "@/pages/api-docs"
import KeysPage from "@/pages/keys"
import Studio from "@/pages/studio"
import TrainPage from "@/pages/train"
import UsagePage from "@/pages/usage"
import Voices from "@/pages/voices"

export default function App() {
  return (
    <VoicesProvider>
      <Routes>
        <Route element={<AppLayout />}>
          <Route index element={<Studio />} />
          <Route path="voices" element={<Voices />} />
          <Route path="train" element={<TrainPage />} />
          <Route path="keys" element={<KeysPage />} />
          <Route path="usage" element={<UsagePage />} />
          <Route path="api" element={<ApiDocs />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </VoicesProvider>
  )
}
