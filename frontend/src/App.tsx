import ProductionApp from "./ProductionApp";
import { SandboxConsole } from "./SandboxConsole";

export default function App() {
  return import.meta.env.PROD ? <ProductionApp /> : <SandboxConsole />;
}
