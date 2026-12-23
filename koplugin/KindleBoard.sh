#!/bin/sh
# Name: Kindle Board
# Author: Wastoneyhuang-Collab
# DontUseFBInk
# 强制 KOReader 启动进 documents 目录（文件管理器），
# 而不是自动打开上次的书——否则看板盖上来之前会先闪出那本书。
echo 1 > /mnt/us/.kb_autostart
/mnt/us/koreader/koreader.sh /mnt/us/documents
