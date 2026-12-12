import React from 'react';
import { TaskWorkspace } from './TaskWorkspace';

export interface TaskWorkspaceViewProps {
  baseApi: string;
}

export const TaskWorkspaceView: React.FC<TaskWorkspaceViewProps> = ({ baseApi }) => {
  return <TaskWorkspace baseApi={baseApi} />;
};

export default TaskWorkspaceView;
