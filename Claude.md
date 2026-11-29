Your task is to create a simulator for the assembler `pytunia`.

You can find an implementation of `pytunia` in the directory `../Pytunia`.
It is also described in Chapter 12 of the lecture notes found at 
`../Kurse/Formal-Languages/Lecture-Notes/formal-languages.pdf`.

The simulator should show three columns. 
 * The first column should show the assembler program written in the syntax of `pytunia`.
 * The second column should show the stack.
   The top of stack, i.e. the cell pointed to by the stack pointer `SP` and the
   the beginning of the stack frame, i.e. the cell pointed to by the local variable pointer `LP`
   should be highlighted.
 * The third column would be a working area:
   For example, if the next assembler command is `iadd`, then the two numbers that are taken
   form the stack should be combined with a `+` operator, the result should be shown and moved to the stack.
   
 At the top there should be a line haveing a *play* button, a *step* button, a *stop* button and a *reset* button.
 
