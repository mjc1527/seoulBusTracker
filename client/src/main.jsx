import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import App from "./App.jsx";
import "./index.css";

// TanStack Query: 서버 데이터를 주기적으로 받아 오고, 받아 온 결과를 보관하는 도구
const queryClient = new QueryClient();

// index.html의 <div id="root"> 안에 App 화면을 그린다.
createRoot(document.getElementById("root")).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <App />
    </QueryClientProvider>
  </StrictMode>
);
