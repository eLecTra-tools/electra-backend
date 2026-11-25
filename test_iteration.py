import tempfile
import os
import subprocess
import re
from latex_validator import sanitize_latex_source, extract_pdflatex_errors

test_docs = {
    'doc1_structure': r'''\documentclass[11pt,a4paper,oneside]{book}
\usepackage[utf8]{inputenc}
\usepackage[margin=1in]{geometry}
\usepackage{amsmath,amssymb}
\usepackage{graphicx}
\usepackage[colorlinks=true, linkcolor=blue, urlcolor=teal]{hyperref}

\title{\textbf{Artificial Neural Networks and Deep Learning}\\[0.5em]\Large Lecture 01: Course Overview}
\author{}
\date{}

\begin{document}
\frontmatter
\maketitle
\tableofcontents
\mainmatter

\chapter{Introduction}
\section{Welcome}
Welcome to the course.
\end{document}
''',

    'doc2_badges_and_links': r'''\documentclass[11pt,a4paper,oneside]{book}
\usepackage[utf8]{inputenc}
\usepackage{amsmath,amssymb}
\usepackage{graphicx}
\usepackage[colorlinks=true, linkcolor=blue, urlcolor=teal]{hyperref}

\title{Lecture Notes}
\author{}
\date{}

\begin{document}
\frontmatter
\maketitle
\tableofcontents
\mainmatter

\chapter{Overview}
\section{Course Logistics}
\noindent\href{file:///tmp/player.html?v=file:///tmp/video.mp4&t=00:46}{\small\color{teal}\textbf{[Video 00:46]}}\par\smallskip
\noindent\href{file:///tmp/slides.pdf#page=5}{\small\color{blue}\textbf{[Slide 5: Logistics]}}\quad\href{file:///tmp/video.mp4#t=01:50}{\small\color{teal}\textbf{[Video 01:50]}}\par\smallskip

Text following badges.
\end{document}
''',

    'doc3_definitions_and_math': r'''\documentclass[11pt,a4paper,oneside]{book}
\usepackage[utf8]{inputenc}
\usepackage{amsmath,amssymb}
\usepackage{graphicx}
\usepackage[colorlinks=true]{hyperref}

\title{Math and Definitions}
\author{}
\date{}

\begin{document}
\mainmatter
\chapter{Foundations}
\section{Definitions}

\begin{definition}[{Machine Learning (Tom Mitchell, 1997)}]
A computer program is said to learn from experience $E$ with respect to task $T$ and performance measure $P$.
\end{definition}

\begin{theorem}[Universal Approximation]
A feedforward network with a single hidden layer can approximate continuous functions.
\end{theorem}

\begin{example}[Vehicle Classification]
Mapping image $x \in \mathbb{R}^d$ to label $y \in \{\text{Car}, \text{Truck}\}$.
\end{example}

\begin{remark}
This is an important remark.
\end{remark}

\end{document}
''',

    'doc4_exam_boxes': r'''\documentclass[11pt,a4paper,oneside]{book}
\usepackage[utf8]{inputenc}
\usepackage{amsmath,amssymb}
\usepackage{graphicx}
\usepackage[colorlinks=true]{hyperref}

\title{Boxes and Environments}
\author{}
\date{}

\begin{document}
\mainmatter
\chapter{Exam Highlights and Custom Environments}

\begin{examessential}[Exam Rules and Safe Exam Browser]
Bring your personal laptop and charger. Linux is not supported.
\end{examessential}

\begin{examessential}[title={SEB Exit Password (Mitchell, 1997)}]
The mock test password is IAmDone.
\end{examessential}

\begin{summarybox}[Lecture Summary]
Key concepts covered today.
\end{summarybox}

\begin{notebox}[Important Note on Attendance]
Class attendance is mandatory.
\end{notebox}

\end{document}
''',

    'doc5_tikz': r'''\documentclass[11pt,a4paper,oneside]{book}
\usepackage[utf8]{inputenc}
\usepackage{amsmath,amssymb}
\usepackage{graphicx}
\usepackage{tikz}
\usetikzlibrary{arrows.meta,positioning,shapes,calc}
\usepackage[colorlinks=true]{hyperref}

\title{Diagrams}
\author{}
\date{}

\begin{document}
\mainmatter
\chapter{Architectures}

\begin{center}
\resizebox{0.9\linewidth}{!}{
\begin{tikzpicture}[box/.style={draw, rectangle, rounded corners, minimum width=2.5cm, minimum height=1cm, align=center}]
    \node[box] (in) {Input Layer};
    \node[box, right=1.5cm of in] (hidden) {Hidden Layer};
    \node[box, right=1.5cm of hidden] (out) {Output Layer};
    \draw[->, thick] (in) -- (hidden);
    \draw[->, thick] (hidden) -- (out);
\end{tikzpicture}
}
\end{center}

\end{document}
''',

    'doc6_edge_cases': r'''\documentclass[11pt,a4paper,oneside]{book}
\usepackage[utf8]{inputenc}
\usepackage{amsmath,amssymb}
\usepackage{graphicx}
\usepackage[colorlinks=true]{hyperref}

% Auto-defined missing environments
\newtcolorbox{titlepage}[1][]{
  enhanced,
  colback=blue!5!white,
  colframe=blue!75!black,
  fonttitle=\bfseries,
  title={Titlepage\ifstrempty{#1}{}{: #1}},
  arc=2mm,
  boxrule=0.8mm,
  breakable
}
\hypersetup{extension=}
\hypersetup{extension=}

\title{Edge Cases Test}
\author{}
\date{}

\begin{document}
\frontmatter
\begin{titlepage}
    \centering
    \Huge Title Page Content\par
\end{titlepage}
\maketitle
\tableofcontents
\mainmatter

\chapter{Chapter One}
\section{Section with Multi-Paragraph Bold}

\textbf{First paragraph of bold text.

Second paragraph of bold text that would fail \text@command.}

\begin{examessential}[title={Rules with commas (A, B, and C)}]
Important exam rule.
\end{examessential}

\end{document}
''',

    'doc7_nested_lists_and_quotes': r'''\documentclass[11pt,a4paper,oneside]{book}
\usepackage[utf8]{inputenc}
\usepackage{amsmath,amssymb}
\usepackage{graphicx}
\usepackage[colorlinks=true]{hyperref}

\title{Lists, Quotes, and Formatting}
\author{}
\date{}

\begin{document}
\mainmatter
\chapter{Pedagogical Dynamics}
\section{Classroom Policies}

\begin{quote}
\textit{``Attendance during shopping week is always very crowded. If attendance remains packed, we will request a larger room from administration.''}
\end{quote}

\begin{itemize}
    \item \textbf{Section 1 (Prof. Matteucci):}
    \begin{itemize}
        \item Schedule: Wednesday 16:30--18:10 and Thursday 14:30--18:00.
        \item Cohort: Surnames O--Z, HPC, and Erasmus students.
    \end{itemize}
    \item \textbf{Section 2 (Prof. Boracchi):}
    \begin{itemize}
        \item Schedule: Monday 08:15--10:15 and Tuesday 10:15--12:15.
        \item Cohort: Surnames A--N.
    \end{itemize}
\end{itemize}

\end{document}
''',

    'doc8_tables_and_math_align': r'''\documentclass[11pt,a4paper,oneside]{book}
\usepackage[utf8]{inputenc}
\usepackage{amsmath,amssymb}
\usepackage{graphicx}
\usepackage[colorlinks=true]{hyperref}

\title{Tables and Math Align}
\author{}
\date{}

\begin{document}
\mainmatter
\chapter{Evaluation Scheme}
\section{Grading Breakdown}

\begin{center}
\begin{tabular}{llr}
\hline
\textbf{Assessment Component} & \textbf{Format} & \textbf{Points} \\
\hline
Written Examination & Digital via Safe Exam Browser & 22--26 pts \\
Homework Challenge & Kaggle Machine Learning Challenge & 5--10 pts \\
Oral Project Defense & Mandatory 10-minute interview & Multiplier $[0, 1]$ \\
\hline
\textbf{Total Maximum Grade} & & \textbf{32 pts (30L)} \\
\hline
\end{tabular}
\end{center}

\begin{align*}
G_t &= r_{t+1} + \gamma r_{t+2} + \gamma^2 r_{t+3} + \dots \\
    &= \sum_{k=0}^{\infty} \gamma^k r_{t+k+1} \quad (\gamma \in [0, 1)).
\end{align*}

\end{document}
''',

    'doc9_all_boxes_and_citations': r'''\documentclass[11pt,a4paper,oneside]{book}
\usepackage[utf8]{inputenc}
\usepackage{amsmath,amssymb}
\usepackage{graphicx}
\usepackage[colorlinks=true]{hyperref}

\title{All Boxes and Citations}
\author{}
\date{}

\begin{document}
\mainmatter
\chapter{Theoretical Foundations}

\begin{definition}[{Supervised Learning (Vapnik, 1995)}]
Given training data $D = \{(x_i, y_i)\}_{i=1}^N$, find function $f \in \mathcal{F}$ minimizing empirical risk.
\end{definition}

\begin{theorem}[No Free Lunch Theorem (Wolpert, 1996)]
No single learning algorithm outperforms all others when averaged across all possible data distributions.
\end{theorem}

\begin{examessential}[Safe Exam Browser Protocol (Academic Year 2026/2027)]
Linux is strictly unsupported. Virtual machines are blocked. Bring your own charger.
\end{examessential}

\begin{summarybox}[Core Machine Learning Paradigms]
Supervised, Unsupervised, and Reinforcement Learning form the triad of computational learning.
\end{summarybox}

\begin{remark}
Reinforcement learning is excluded from this syllabus.
\end{remark}

\end{document}
''',

    'doc10_broken_tikz_decimal_nodes': r'''\documentclass[11pt,a4paper,oneside]{book}
\usepackage{amsmath,amssymb}
\usepackage{tikz}
\usetikzlibrary{arrows.meta}
\title{Broken TikZ with Decimal Node Loops}
\author{}
\date{}
\begin{document}
\mainmatter
\chapter{Neural Networks}
\section{Dropout and Architecture}

\begin{tikzpicture}[scale=0.9, >=Stealth]
  % Input
  \foreach \y in {1,2,3}
    \node[circle, draw] (in\y) at (0, \y) {$x_\y$};
  % Hidden layer with decimal y-positions and node names
  \foreach \y in {0.5,1.5,2.5,3.5}
    \node[circle, draw] (h\y) at (1.5, \y) {};
  % Output
  \node[circle, draw] (out) at (3, 2) {$y$};
  % Connections with decimal loop references
  \foreach \i in {1,2,3}
    \foreach \j in {0.5,1.5,2.5,3.5}
      \draw[->] (in\i) -- (h\j);
  \foreach \j in {0.5,1.5,2.5,3.5}
    \draw[->] (h\j) -- (out);
\end{tikzpicture}

\end{document}
'''
}

if __name__ == '__main__':
    all_passed = True
    for name, doc in test_docs.items():
        print(f'=== Testing {name} ===')
        sanitized = sanitize_latex_source(doc, dest_dir='/tmp')
        with tempfile.TemporaryDirectory() as td:
            tex_path = os.path.join(td, f'{name}.tex')
            with open(tex_path, 'w') as f:
                f.write(sanitized)
            res = subprocess.run(['pdflatex', '-interaction=nonstopmode', '-output-directory=' + td, tex_path], capture_output=True, text=True)
            if res.returncode == 0:
                print(f'[{name}] SUCCESS: Returncode 0')
                overfulls = [l for l in res.stdout.splitlines() if 'Overfull' in l]
                if overfulls:
                    print(f'[{name}] Notice: {len(overfulls)} overfull box warnings')
                    for of in overfulls[:3]:
                        print(f'   {of}')
            else:
                all_passed = False
                print(f'[{name}] FAILED: Returncode {res.returncode}')
                for l in res.stdout.splitlines():
                    if l.startswith('!') or 'Error' in l or l.startswith('l.'):
                        print('  ', l)

    if all_passed:
        print(f'\n>>> ALL {len(test_docs)} DOCUMENTS COMPILED SUCCESSFULLY WITH RETURNCODE 0! <<<')
    else:
        print('\n>>> SOME DOCUMENTS FAILED COMPILATION. <<<')
