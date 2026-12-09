import type { Metadata } from "next";
import "./globals.css";
import { AccountSession } from "../components/account-session";

export const metadata: Metadata = {
  title: "DevFlow RAG",
  description: "技术故障知识检索与诊断平台",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="zh-CN"><body><AccountSession>{children}</AccountSession></body></html>;
}
