import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import "./styles.css";
import { InvestigationLayout, Shell } from "./components/Layout";
import Home from "./pages/Home";
import Overview from "./pages/Overview";
import Content from "./pages/Content";
import Narratives from "./pages/Narratives";
import Claims from "./pages/Claims";
import Coordination from "./pages/Coordination";
import Propagation from "./pages/Propagation";
import Walkthrough from "./pages/Walkthrough";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <BrowserRouter>
      <Routes>
        <Route path="/" element={<Shell><Home /></Shell>} />
        <Route path="/walkthrough" element={<Shell><div className="page"><Walkthrough /></div></Shell>} />
        <Route path="/inv/:id" element={<InvestigationLayout />}>
          <Route index element={<Navigate to="overview" replace />} />
          <Route path="overview" element={<Overview />} />
          <Route path="content" element={<Content />} />
          <Route path="narratives" element={<Narratives />} />
          <Route path="narratives/:nid" element={<Narratives />} />
          <Route path="claims" element={<Claims />} />
          <Route path="coordination" element={<Coordination />} />
          <Route path="propagation" element={<Propagation />} />
          <Route path="walkthrough" element={<Walkthrough />} />
        </Route>
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </BrowserRouter>
  </StrictMode>,
);
