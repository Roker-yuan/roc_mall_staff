import { useDrafts } from '../SessionDrafts';
import { useLocation } from 'react-router-dom';
import { useLayoutEffect, useRef } from 'react';

import { cn } from '@/lib/utils';

import { CHAT_MAIN_CLASS } from './chatPageStyles';
import type { UseChatSession } from './useChatSession';
import ChatHeader from './components/ChatHeader';
import MessageList from './components/MessageList';
import Composer from './components/Composer';

export default function ChatPage({ chat }: { chat: UseChatSession }) {
  const location = useLocation();
  const drafts = useDrafts();
  const currentKey = useRef('');
  useLayoutEffect(() => {
    const path = location.pathname;
    if (currentKey.current !== path) {
      currentKey.current = path;
      chat.setInput(drafts.read(path));
      return;
    }
    drafts.write(path, chat.input);
  }, [drafts, location.pathname, chat.input, chat.setInput]);

  return (
    <main className={cn(CHAT_MAIN_CLASS, 'flex-1')}>
      <ChatHeader chat={chat} />
      <MessageList chat={chat} />
      <Composer chat={chat} />
    </main>
  );
}
