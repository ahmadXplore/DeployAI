import { useState } from "react";
import { createRoot } from "react-dom/client";
import "./style.css";

function App() {
  const [message, setMessage] = useState("React is ready for the DeployAI build test.");

  return (
    <main className="card">
      <p className="eyebrow">DEPLOYAI BUILD TEST</p>
      <h1>React + Vite build succeeded</h1>
      <p>{message}</p>
      <button onClick={() => setMessage("The React interaction works.")}>
        Test interaction
      </button>
    </main>
  );
}

createRoot(document.getElementById("root")).render(<App />);
