"use client";

import Header from "@/components/Header";
import InputBar from "@/components/InputBar";
import MessageArea from "@/components/MessageArea";
import { useRef, useEffect, useState } from "react";

export default function Home() {
  const [mounted, setMounted] = useState(false);

  const [messages, setMessages] = useState<any[]>([
    { id: 1, content: "Hi there, how can I help you?", isUser: false }
  ]);

  const [currentMessage, setCurrentMessage] = useState("");
  const [checkpointId, setCheckpointId] = useState<string | null>(null);

  useEffect(() => {
    setMounted(true);
  }, []);

  if (!mounted) return null;

  const handleSubmit = (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!currentMessage.trim()) return;
    
    const userMsgId = crypto.randomUUID();
    const aiMsgId = crypto.randomUUID();

    setMessages(prev => [
      ...prev,
      { id: userMsgId, content: currentMessage, isUser: true },
      { id: aiMsgId, content: "", isUser: false, isLoading: true }
    ]);

    const question = currentMessage;
    setCurrentMessage("");

    const API_BASE = process.env.NEXT_PUBLIC_API_BASE || "http://localhost:8000";
    let url = `${API_BASE}/chat_stream/${encodeURIComponent(question)}`;

    if (checkpointId) url += `?checkpoint_id=${checkpointId}`;

    let buffer = "";
    let isClosedNormally = false;
    let hasReceivedContent = false;
    let hasReceivedAnything = false;

    const es = new EventSource(url);

    es.onmessage = (e) => {
      hasReceivedAnything = true;
      const data = JSON.parse(e.data);

      if (data.type === "checkpoint") {
        setCheckpointId(data.checkpoint_id);
      }

      if (data.type === "content") {
        hasReceivedContent = true;
        buffer += data.content;
        setMessages(prev =>
          prev.map(m =>
            m.id === aiMsgId ? { ...m, content: buffer, isLoading: false } : m
          )
        );
      }

      if (data.type === "end") {
        isClosedNormally = true;
        es.close();
      }
    };

    es.onerror = () => {
      if(isClosedNormally || hasReceivedAnything) {
        es.close();
        return;
      }

      es.close();
      setMessages(prev =>
        prev.map(m =>
          m.id === aiMsgId ? { ...m, content: "Error occurred", isLoading: false } : m
        )
      );
    };
  };

  return (
    <div className="h-screen flex justify-center items-center bg-gray-100">
      <div className="w-[70%] h-[90%] bg-white rounded-xl shadow-lg flex flex-col">
        <Header />
        <MessageArea messages={messages} />
        <InputBar
          currentMessage={currentMessage}
          setCurrentMessage={setCurrentMessage}
          onSubmit={handleSubmit}
        />
      </div>
    </div>
  );
}
