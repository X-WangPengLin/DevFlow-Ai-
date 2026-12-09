# Kubernetes 容器重启演示说明

这份文件是 DevFlow RAG 的演示夹具，描述 Kubernetes 1.36 的常见排查现象。例子使用虚构的 Pod。

## CrashLoopBackOff

CrashLoopBackOff indicates that a container repeatedly exits and Kubernetes delays subsequent restart attempts. The status alone does not identify the root cause. For a Pod named demo-api in the lab namespace, inspect the last termination reason and exit code with kubectl describe pod demo-api -n lab. Use kubectl logs demo-api -n lab --previous to inspect the previous container instance's output.

## OOMKilled

When the last termination reason for the same container is OOMKilled, compare its memory limit and usage around termination. Confirm the cause with that observation and other available data. A historical OOMKilled case is a troubleshooting clue for a new Pod, whose own observations still determine the conclusion.
