// The customer app's routes. `/c` is the page the wall QR opens (design
// doc: "The wall QR"); `/parent` is the page a parent opens from the email
// to sign an under-18's health form. Any other path goes to `/c`.
import { Navigate, Route, Routes } from "react-router";
import { Layout } from "./Layout";
import { CheckIn } from "./pages/CheckIn";
import { ParentSign } from "./pages/ParentSign";

export function App() {
  return (
    <Layout>
      <Routes>
        <Route path="/c" element={<CheckIn />} />
        <Route path="/parent" element={<ParentSign />} />
        <Route path="*" element={<Navigate to="/c" replace />} />
      </Routes>
    </Layout>
  );
}
